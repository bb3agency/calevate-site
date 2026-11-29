"""After-call language work: which language a call was in, English for each turn, and the
summary in both English and the call's language (founder decisions 4 and 5, 10 Oct 2026).

ONE MODEL ROUND TRIP PER CALL in the common case, on the Sarvam chat leg the first
extraction pass already uses, made from REDACTED text only: `transcript_turns.
text_redacted` and the redacted English summary. So the English turns are redacted like
the originals by construction (they are a translation of the redacted words), and nothing
here widens what the first pass already sends. It runs in the post-call worker, never in a
request handler, and is metered at our cost under `ASSIST_FEATURE_CALL_LANGUAGE` by the
caller (hard rule 7).

The engine cannot be asked for its summary in a given language (ThinnestAI has no field for
it: create-agent.md:1024-1026, mirror 2026-10-08, and docs.thinnest.ai read 10 Oct 2026),
so whichever of the two summaries it did not write is produced here.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

import httpx
from calevate_shared.engine import SARVAM_DEFAULT_LLM
from calevate_shared.extraction import clip_headline
from calevate_shared.languages import find_language, script_languages
from calevate_shared.spoken_guard import reads_as_romanised

from apps.api.core.logging import get_logger
from apps.workers import chat
from apps.workers.chat import TokenUsage
from apps.workers.extraction import (
    EXTRACTION_TIMEOUT_S,
    SARVAM_CHAT_URL,
    _first_json_object,
)
from apps.workers.redaction import MASK, PHONE_MASK, redact

log = get_logger(__name__)

#: Unicode blocks of the Indic scripts a caller here writes in, and the language each one
#: stands for when the agent's own language does not already say, from the one language
#: table (`calevate_shared.languages.script_languages`). Devanagari is Hindi unless the
#: agent speaks Marathi.
_SCRIPT_BLOCKS: Final[tuple[tuple[int, int, str], ...]] = tuple(
    (script.block[0], script.block[1], language.bcp47)
    for script, language in script_languages()
    if script.block is not None
)

#: Turns per request. A turn here is a sentence or two, so forty of them and their
#: translations stay well inside `MAX_TOKENS` while a long call costs a few requests.
TURNS_PER_REQUEST: Final = 40
MAX_TOKENS: Final = 4096
#: Off, because translating lines and restating a summary needs no thinking, and Sarvam's
#: default (`low`) bills its reasoning as completion tokens inside `MAX_TOKENS`: a 1.5-minute
#: Telugu call (production usage rows, 24 Oct 2026) paid 19.5k output tokens for 2.2k in,
#: and a second pass on it 16.0k for 1.7k. An answer that still comes back cut off or
#: unreadable takes the failure path in `run_language_pass`, which leaves the call `failed`
#: for "Try again" and the backfill rather than dropping its English.
REASONING_EFFORT: Final[chat.ReasoningEffort] = "off"
#: Seconds the whole pass may take, all chunks and splits together. It runs inside the
#: post-call job (`WorkerSettings.job_timeout`, 300 s) after extraction; a slow provider
#: answering chunk after chunk once ran past that limit, and arq's cancellation then cost
#: the call its summary, outcome, lead and metering, on every retry.
LANGUAGE_PASS_BUDGET_S: Final = 120.0
#: The longest English summary or call-language summary kept.
SUMMARY_MAX: Final = 2000


def _block_of(char: str) -> str | None:
    point = ord(char)
    for low, high, tag in _SCRIPT_BLOCKS:
        if low <= point <= high:
            return tag
    return None


def has_indic_script(text: str) -> bool:
    return any(_block_of(char) is not None for char in text)


def is_english(tag: str | None) -> bool:
    return bool(tag) and str(tag).lower().startswith("en")


def call_language(texts: Sequence[str], *, agent_language: str) -> str:
    """The call's language as a BCP-47 tag: the script most of the words were written in,
    or the agent's own language when the transcript is all Latin letters (English, or an
    Indian language the STT romanised)."""
    counts: dict[str, int] = {}
    for text in texts:
        for char in text:
            tag = _block_of(char)
            if tag is not None:
                counts[tag] = counts.get(tag, 0) + 1
    if not counts:
        return agent_language
    dominant = max(counts, key=lambda tag: counts[tag])
    # An agent speaking Marathi writes Devanagari too: the agent's tag wins when its script
    # is the one the call was written in.
    if _script_tag_of_language(agent_language) == dominant:
        return agent_language
    return dominant


def _script_tag_of_language(tag: str) -> str | None:
    """The `_SCRIPT_BLOCKS` tag whose script `tag` is written in, by its endonym."""
    language = find_language(tag)
    if language is None:
        return None
    for char in language.endonym:
        block = _block_of(char)
        if block is not None:
            return block
    return None


def language_name(tag: str) -> str:
    language = find_language(tag)
    return language.english_name if language is not None else tag


@dataclass(slots=True)
class LanguagePass:
    """What the pass produced. Every text is redacted; empty means "not produced"."""

    turns_en: dict[int, str] = field(default_factory=dict)
    summary_en: str = ""
    summary_local: str = ""
    usage: TokenUsage | None = None
    failed: bool = False
    #: Lines and summaries left without English because their English changed or dropped a
    #: number or a placeholder, even after the one repair round (`unfaithful`).
    unfaithful: int = 0


#: The placeholders `redaction.redact` writes, which a translation must carry unchanged:
#: "[redacted]" and "[phone ••12]".
_PLACEHOLDER: Final = re.compile(
    re.escape(MASK) + "|" + r"\d{2}".join(re.escape(part) for part in PHONE_MASK.split("{last2}"))
)
#: A number as written: digits of any script (`\d` is Unicode-aware on `str`), with the
#: separators a count, an amount, a time or a date uses inside it.
_NUMBER: Final = re.compile(r"\d+(?:[.,:/]\d+)*")


def _number_key(token: str) -> tuple[str, ...]:
    """One number as a comparable key: Indic digits as ASCII (Telugu 500 reads "500"), the
    thousands commas gone ("1,50,000" is "150000"), leading zeros gone, and the parts a
    time or a date splits into kept apart ("10.30" and "10:30" are one time)."""
    ascii_digits = "".join(str(int(c)) if c.isdecimal() else c for c in token)
    parts = re.split(r"[.:/]", ascii_digits.replace(",", ""))
    return tuple(part.lstrip("0") or "0" for part in parts)


def must_keep(source: str) -> dict[tuple[str, ...], str]:
    """What an English rendering of `source` must carry: every placeholder, and every
    number written in digits, each keyed for comparison with how it is written."""
    keep: dict[tuple[str, ...], str] = {}
    for placeholder in _PLACEHOLDER.findall(source):
        keep[("placeholder", placeholder)] = placeholder
    for token in _NUMBER.findall(_PLACEHOLDER.sub(" ", source)):
        keep.setdefault(_number_key(token), token)
    return keep


def unfaithful(source: str, english: str) -> list[str]:
    """What `english` dropped or changed of `source`'s numbers and placeholders, as written
    in `source`; empty when it carries all of them.

    A number said in words in the source ("five hundred") is not checked: only digits can be
    compared without a model, and the prompt asks for digits wherever the line has them. A
    number the English adds is not checked either, because a translation rightly writes as
    digits what the line said in words. So this never refuses a faithful line for the form of
    a number it was given; it refuses one that lost or altered a figure the line had."""
    kept = must_keep(english)
    return [shown for key, shown in must_keep(source).items() if key not in kept]


def _script_words(language: str, tag: str) -> str:
    """How the call-language summary must be written: in the language's own script, named
    by its endonym, because "natural spoken Telugu" alone came back in Latin letters."""
    found = find_language(tag)
    endonym = f" ({found.endonym})" if found is not None and found.endonym else ""
    return f"in the {language} script{endonym}, never in Latin letters"


def _prompt(
    *,
    language: str,
    tag: str,
    turns: Sequence[tuple[int, str]],
    summary_en: str,
    summary_local: str,
    want_summaries: bool,
    summary_romanised: str = "",
    business_name: str = "",
) -> str:
    lines = "\n".join(
        json.dumps({"i": idx, "text": text}, ensure_ascii=False) for idx, text in turns
    )
    asks = [
        '"turns": a list of {"i": <the same i>, "en": "<the line in natural English>"} for '
        "every line below. Translate meaning, not word by word. Write the names of people "
        "and places in English letters as they sound, never translated into a meaning. "
        "Write every number, amount, date and time with the same digits as the line, and "
        "keep units such as rupees, lakh or crore as said. Keep how each person speaks: "
        "polite or casual, and words of respect such as sir or madam. Keep every bracketed "
        "placeholder exactly as written. If a line is already entirely English, return it "
        "unchanged."
    ]
    # A romanised summary is the source only when neither real one exists, and then both
    # are written from it.
    romanised = summary_romanised if not (summary_en or summary_local) else ""
    if want_summaries and (summary_en or romanised) and not summary_local:
        asks.append(
            f'"summary_local": the summary below, written in natural spoken {language} the '
            "way a person in India would say it, mixing in English words people actually "
            f"use, {_script_words(language, tag)}. Same facts, nothing added: every name, "
            "number, amount, date and time unchanged."
        )
    if want_summaries and (summary_local or romanised) and not summary_en:
        asks.append(
            '"summary_en": the summary below, in plain English: English words and English '
            "grammar. Same facts, nothing added: every name, number, amount, date and time "
            'unchanged. Call the person "the caller" or "they", '
            'never "he" or "she": a verb ending or a name does not say how they want to be '
            "referred to."
        )
    summary_block = ""
    if want_summaries and (summary_en or summary_local or romanised):
        summary_block = f"\nSummary:\n{summary_en or summary_local or romanised}\n"
    return (
        f"You are translating a phone call from {language} into English for a business owner."
        f"{_name_line(business_name)}"
        "\nReturn ONLY a JSON object with these keys:\n- "
        + "\n- ".join(asks)
        + f"\n{summary_block}\nLines (one JSON object per line):\n{lines}\n"
    )


def _name_line(business_name: str) -> str:
    """The business's own spelling of its name, quoted as data; empty without one.

    A name written in Telugu or Hindi script is otherwise transliterated by ear, with
    scholarly marks ("Raiṭa Khāta" for "Rytu Khata" in a 23 Nov 2026 call's summary). The
    extraction model is told the same (`calevate_shared.extraction._business_line`), and
    `spell_business_name` still corrects what comes back."""
    name = " ".join(business_name.split()).replace('"', "\N{RIGHT DOUBLE QUOTATION MARK}")
    if not name:
        return ""
    return (
        f'\nThe business is called "{name}". Wherever a line or a summary names the business, '
        "or a product or service of that name, write the name in English exactly as given "
        "here, never a spelling of how it sounds, and never with accents or marks such as ā or ṭ."
    )


def _clean(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return redact(value.strip()).text[:SUMMARY_MAX]


def _repair_prompt(
    *,
    language: str,
    tag: str,
    lines: Sequence[tuple[int, str, Sequence[str]]],
    summaries: dict[str, list[str]],
    summary_source: str,
    business_name: str,
) -> str:
    """The one repair round's request: only the items whose English lost or changed a number
    or a placeholder, each with what it must keep."""
    asks = [
        '"turns": a list of {"i": <the same i>, "en": "<the line in natural English>"} for '
        "every line below."
    ]
    for key, keep in summaries.items():
        form = (
            "in plain English: English words and English grammar"
            if key == "summary_en"
            else f"in natural spoken {language}, {_script_words(language, tag)}"
        )
        asks.append(
            f'"{key}": the summary below, {form}, keeping exactly: '
            + json.dumps(list(keep), ensure_ascii=False)
            + "."
        )
    rows = "\n".join(
        json.dumps({"i": idx, "text": text, "keep": list(keep)}, ensure_ascii=False)
        for idx, text, keep in lines
    )
    summary_block = f"\nSummary:\n{summary_source}\n" if summaries else ""
    return (
        f"You are correcting a translation of a phone call from {language} into English for a "
        f"business owner.{_name_line(business_name)}"
        "\nAn earlier translation of each item below lost or changed a number or a placeholder. "
        'Write it again, keeping every value listed under "keep" exactly as written there: the '
        "same digits, and each bracketed placeholder unchanged. Translate meaning, not word by "
        "word. Same facts, nothing added."
        "\nReturn ONLY a JSON object with these keys:\n- "
        + "\n- ".join(asks)
        + f"\n{summary_block}\nLines (one JSON object per line):\n{rows}\n"
    )


async def _ask(leg: chat.ChatLeg, prompt: str) -> chat.ChatOutcome:
    """One request of the pass: temperature 0, a JSON answer, reasoning off."""
    return await chat.complete(
        leg,
        [{"role": "user", "content": prompt}],
        timeout_s=EXTRACTION_TIMEOUT_S,
        temperature=0,
        response_format={"type": "json_object"},
        max_tokens=MAX_TOKENS,
        reasoning_effort=REASONING_EFFORT,
    )


_PROVIDER_ERRORS: Final = (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError)
_SUMMARY_KEYS: Final = ("summary_local", "summary_en")


async def run_language_pass(
    *,
    api_key: str,
    language: str,
    turns: Sequence[tuple[int, str]],
    summary_en: str,
    summary_local: str,
    summary_romanised: str = "",
    business_name: str = "",
) -> LanguagePass:
    """Translate `turns` (idx, REDACTED text) into English and fill whichever summary is
    missing; with only `summary_romanised` (the call's language in Latin letters, which is
    neither), both are written from it. `business_name` is the business's own spelling of
    its name, which the English must copy (`_name_line`). A summary that comes back in the
    wrong form is dropped rather than stored as the other: an English one that
    `reads_as_romanised`, or a call-language one in Latin letters where the language has its
    own script. A provider failure returns `failed=True` with whatever earlier chunks
    produced; it never raises, because nothing here may cost the call its pipeline.

    FAITHFUL OR NOT AT ALL. A line or a summary whose English lost or changed a number or a
    placeholder of its source (`unfaithful`) is asked for once more, alone, naming what it
    must keep; still wrong, it is left without English (`LanguagePass.unfaithful` counts
    it). A wrong amount or day in the English an owner acts on is worse than a line they
    read in the call's own language, which the screen shows when there is no English."""
    result = LanguagePass()
    leg = chat.ChatLeg(
        url=SARVAM_CHAT_URL, api_key=api_key, wire_model=SARVAM_DEFAULT_LLM, dialect="sarvam"
    )
    name = language_name(language)
    chunks = [turns[i : i + TURNS_PER_REQUEST] for i in range(0, len(turns), TURNS_PER_REQUEST)]
    if not chunks:
        chunks = [[]]
    originals = dict(turns)
    answered: list[TokenUsage | None] = []
    # What the repair round owes: lines by index and summaries by key, with what each lost.
    owed_lines: dict[int, list[str]] = {}
    owed_summaries: dict[str, list[str]] = {}
    romanised_source = summary_romanised if not (summary_en or summary_local) else ""
    summary_source = summary_en or summary_local or romanised_source
    own_script = _script_tag_of_language(language) is not None

    def take(
        body: dict[str, Any],
        *,
        summaries: Collection[str],
        lines: Collection[int] | None = None,
    ) -> None:
        """Keep what is faithful in one answer among the `lines` (all, when None) and
        `summaries` it was asked for; note in `owed_*` what is not."""
        asked = originals if lines is None else lines
        rows = body.get("turns")
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            idx = row.get("i")
            english = _clean(row.get("en"))
            if not (isinstance(idx, int) and idx in asked and english):
                continue
            lost = unfaithful(originals[idx], english)
            if lost:
                owed_lines[idx] = lost
                continue
            owed_lines.pop(idx, None)
            result.turns_en[idx] = english
        local = _clean(body.get("summary_local"))
        english = _clean(body.get("summary_en"))
        written = {
            "summary_local": local if not own_script or has_indic_script(local) else "",
            "summary_en": "" if reads_as_romanised(english) else english,
        }
        for key, value in written.items():
            if key not in summaries:
                continue
            lost = unfaithful(summary_source, value) if value else []
            if lost:
                owed_summaries[key] = lost
            elif value:
                owed_summaries.pop(key, None)
                setattr(result, key, value)

    # (chunk, asks for the summaries), consumed from the front. A chunk cut off at
    # `MAX_TOKENS` is split in half and both halves go back to the front, in order: 4096 is
    # the highest cap Sarvam's lowest tier accepts, so raising the cap is not an option
    # (`extraction.EXTRACTION_MAX_TOKENS`).
    work: list[tuple[Sequence[tuple[int, str]], bool]] = [
        (chunk, number == 0 and not is_english(language)) for number, chunk in enumerate(chunks)
    ]
    try:
        async with asyncio.timeout(LANGUAGE_PASS_BUDGET_S):
            while work:
                chunk, want_summaries = work.pop(0)
                if not chunk and not want_summaries:
                    continue
                prompt = _prompt(
                    language=name,
                    tag=language,
                    turns=chunk,
                    summary_en=summary_en,
                    summary_local=summary_local,
                    want_summaries=want_summaries,
                    summary_romanised=summary_romanised,
                    business_name=business_name,
                )
                try:
                    outcome = await _ask(leg, prompt)
                except _PROVIDER_ERRORS as exc:
                    log.warning("call_language_pass_failed", extra={"error": type(exc).__name__})
                    result.failed = True
                    return result
                # Every answered chunk counts; one with no usage block marks the total incomplete
                # rather than vanishing from it (`chat.sum_usage`).
                answered.append(outcome.usage)
                result.usage = chat.sum_usage(answered)
                if outcome.finish_reason == "length":
                    log.warning(
                        "call_language_pass_truncated",
                        extra={"turns": len(chunk), "summaries": want_summaries},
                    )
                    if len(chunk) > 1:
                        half = len(chunk) // 2
                        work[:0] = [(chunk[:half], want_summaries), (chunk[half:], False)]
                        continue
                    result.failed = True
                body = _first_json_object(outcome.content)
                if chunk and not isinstance(body.get("turns"), list):
                    # An answer with no readable lines is a failed chunk, not a call whose
                    # lines were all English already: `ready` here would hide the gap.
                    log.warning("call_language_pass_unreadable", extra={"turns": len(chunk)})
                    result.failed = True
                take(body, summaries=_SUMMARY_KEYS if want_summaries else ())
            if owed_lines or owed_summaries:
                # ONE repair round: what is still wrong after it is left without English
                # rather than asked for again.
                prompt = _repair_prompt(
                    language=name,
                    tag=language,
                    lines=[(idx, originals[idx], lost) for idx, lost in sorted(owed_lines.items())],
                    summaries=dict(owed_summaries),
                    summary_source=summary_source,
                    business_name=business_name,
                )
                try:
                    outcome = await _ask(leg, prompt)
                except _PROVIDER_ERRORS as exc:
                    log.warning("call_language_repair_failed", extra={"error": type(exc).__name__})
                    result.failed = True
                else:
                    answered.append(outcome.usage)
                    result.usage = chat.sum_usage(answered)
                    take(
                        _first_json_object(outcome.content),
                        summaries=set(owed_summaries),
                        lines=set(owed_lines),
                    )
    except TimeoutError:
        # Over budget: what the answered chunks gave is kept, and the call is left `failed`
        # for `call_translation`'s retry sweep rather than costing the rest of the pipeline.
        log.warning("call_language_pass_over_budget", extra={"turns": len(turns)})
        result.failed = True
    result.unfaithful = len(owed_lines) + len(owed_summaries)
    if result.unfaithful:
        # Counts only (hard rule 6): never the line, the number or the summary.
        log.warning(
            "call_language_unfaithful_dropped",
            extra={"lines": len(owed_lines), "summaries": len(owed_summaries)},
        )
    return result


def differs(original: str, english: str) -> bool:
    """Is `english` a translation rather than the same line handed back?"""
    return " ".join(original.split()).casefold() != " ".join(english.split()).casefold()


def untranslated_turns(
    turns: Sequence[tuple[int, str, str | None]], *, language: str
) -> list[tuple[int, str]]:
    """`(idx, redacted text)` of the turns that still need English: spoken words, no
    `text_en` yet, and either in an Indic script or on a call that was not in English."""
    return [
        (idx, body)
        for idx, body, english_text in turns
        if body.strip()
        and english_text is None
        and (has_indic_script(body) or not is_english(language))
    ]


def english_lines(pending: Sequence[tuple[int, str]], done: LanguagePass) -> dict[int, str]:
    """The pass's English for `pending`, minus the lines it handed back unchanged."""
    originals = dict(pending)
    return {
        idx: english
        for idx, english in done.turns_en.items()
        if differs(originals.get(idx, ""), english)
    }


def romanised_local(summary_local: str, *, language: str) -> bool:
    """Is the stored call-language summary the call's language in Latin letters?

    The pipeline files a romanised summary there while the language pass has not yet
    written the real two (D-931), so the screen shows the call's own words at once; the
    pass then takes it as the source of both and replaces it with the language's script.
    """
    return (
        bool(summary_local.strip())
        and not is_english(language)
        and _script_tag_of_language(language) is not None
        and not has_indic_script(summary_local)
    )


def caller_english(turns: Sequence[tuple[str, str, str | None]], *, language: str) -> str:
    """The caller's lines in English, from `(speaker, text, text_en)`, to check a summary's
    claim about them against their own words: a line's English when it has one, else the
    line itself when it is English. Empty before the pass on a call in another language."""
    return " ".join(
        english or (body if is_english(language) and not has_indic_script(body) else "")
        for speaker, body, english in turns
        if speaker == "caller"
    )


def headline_from_summary(summary: str) -> str | None:
    """The headline drawn from an English summary when the model wrote none: its first
    sentence, redacted, clipped to one line."""
    head = summary
    for mark in (". ", "? ", "! "):
        before, sep, _ = summary.partition(mark)
        if sep:
            head = before + mark.strip()
            break
    if not head.strip():
        return None
    return clip_headline(redact(head).text) or None


__all__ = [
    "MAX_TOKENS",
    "REASONING_EFFORT",
    "TURNS_PER_REQUEST",
    "LanguagePass",
    "call_language",
    "caller_english",
    "differs",
    "english_lines",
    "has_indic_script",
    "headline_from_summary",
    "is_english",
    "language_name",
    "must_keep",
    "reads_as_romanised",
    "romanised_local",
    "run_language_pass",
    "unfaithful",
    "untranslated_turns",
]
