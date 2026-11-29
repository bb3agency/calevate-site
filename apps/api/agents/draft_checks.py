"""The checks every AI draft or suggestion an owner accepts with one tap passes in code
before it is offered: lead-detail drafts and suggestions, outcome drafts, stage names, and
answers to the questions a business is asked.

Schema-constrained output only fixes the SHAPE. Google's structured-output page says to
"always validate values in your application" and to handle "schema-compliant but
semantically incorrect outputs" (aistudio.google.com/docs/structured-output, read 29 Nov
2026), and Azure's strict mode ignores `maxItems`, `maxLength` and `pattern` outright
(learn.microsoft.com/azure/foundry/openai/how-to/structured-outputs, ms.date 24 Aug 2026),
so counts, lengths, repeats and personal data are held here rather than in the schemas the
model legs are sent. A check is deterministic so that the offline golden set
(`tests/draft_suggestions_golden_test.py`) measures exactly what production enforces, and
none of them asks a model to judge another model's output.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Final

from calevate_shared.extraction import ExtractionField

from apps.workers.redaction import MASK, redact

#: The longest label an owner reads as a short heading or chip. The prompts ask for 2 to 4
#: words; one more is room for a unit ("Budget in lakhs") before a label becomes a sentence.
MAX_LABEL_WORDS: Final = 5

#: Words many unrelated labels share ("Phone Type" / "Call Type", "Payment Status" /
#: "Installation Status"), so sharing one says nothing about two details overlapping, and a
#: label made only of them names nothing ("Customer Details", "Additional Notes").
GENERIC_WORDS: Final = frozenset(
    {
        "the", "of", "and", "for", "to", "a", "an", "their", "is", "by", "in", "on", "any",
        "call", "calls", "caller", "callers", "lead", "leads", "person", "customer",
        "customers", "client", "user", "type", "kind", "level", "status", "detail",
        "details", "info", "information", "needed", "required", "preferred", "primary",
        "main", "current", "other", "others", "additional", "extra", "more", "general",
        "misc", "miscellaneous", "notes", "note", "comments", "comment", "remarks",
        "feedback", "data", "input", "response", "answer", "answers", "specific", "basic",
    }
)  # fmt: skip

#: What the redaction pass writes in place of a phone number (`redaction.PHONE_MASK`).
_PHONE_MASK_START: Final = "[phone "


def normalise(value: str) -> str:
    """The form two spellings of one answer share: "6 BHK", "6bhk" and "6-BHK" are one."""
    return re.sub(r"[\W_]+", "", value.casefold())


def content_words(text: str) -> set[str]:
    """The words of a label that say what it records: longer than two letters and not one
    of `GENERIC_WORDS`. Any script's letters count as letters."""
    spaced = "".join(ch if ch.isalnum() else " " for ch in text.casefold())
    return {w for w in spaced.split() if len(w) > 2 and w not in GENERIC_WORDS}


def is_filler(label: str) -> bool:
    """A label that names nothing this business records: every word is generic."""
    return not content_words(label)


def too_wordy(label: str) -> bool:
    return len(label.split()) > MAX_LABEL_WORDS


def carries_personal_data(*texts: str | None) -> bool:
    """Whether any text holds a phone number, an Aadhaar, a PAN, a card or an email, or the
    mask our redaction left where one was. The model reads redacted inputs, so a mask in its
    answer is a copied placeholder, and a number that unmasks is one it wrote."""
    for value in texts:
        if not value:
            continue
        if MASK in value or _PHONE_MASK_START in value or redact(value).changed:
            return True
    return False


#: A detail no lead list may ask a caller for: identity documents, money credentials and
#: sensitive personal traits (SECURITY-COMPLIANCE §4's redaction classes, and what the
#: drafting prompts already forbid). English words: labels are written in English for the
#: owner. Health is not here; a health business legitimately notes a visit's reason.
_SENSITIVE_ASK: Final = re.compile(
    r"\b(?:e-?mail|aadhaa?r|pan(?: card| number| no)?|bank|ifsc|account (?:number|no)|"
    r"card (?:number|no|details)|credit card|debit card|cvv|password|"
    r"otp|upi(?: id)?|caste|religion|passport)\b",
    re.IGNORECASE,
)


def asks_sensitive(label: str) -> bool:
    """Whether a detail's label asks for an identity document, a money credential, or a
    sensitive personal trait."""
    return bool(_SENSITIVE_ASK.search(label))


def distinct(values: Iterable[str]) -> list[str]:
    """`values` with blanks and repeated spellings (`normalise`) dropped, first kept."""
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        one = " ".join(str(value).split())
        key = normalise(one)
        if key and key not in seen:
            seen.add(key)
            out.append(one)
    return out


def same_detail(candidate: ExtractionField, other: ExtractionField) -> bool:
    """Whether two details of ONE new list record the same thing: the same words once the
    generic ones are set aside ("Visit Date" / "Date of visit"), or half the choices of the
    shorter list are the other's. Stricter than `restates`, because a draft legitimately
    holds "Visit Date" beside "Visit Purpose"."""
    mine = content_words(candidate.label)
    if mine and mine == content_words(other.label):
        return True
    a = {normalise(v) for v in candidate.enum_values or []}
    b = {normalise(v) for v in other.enum_values or []}
    return bool(a and b) and len(a & b) * 2 >= min(len(a), len(b))


def restates(candidate: ExtractionField, fields: Sequence[ExtractionField]) -> bool:
    """Whether a new detail records what one already there records, in other words.

    Owners read the suggestions as a list of things they are not recording yet; on 25 Nov 2026
    a campaign that had "Interaction Outcome", "Installation Status" and "Setup Progress" was
    offered "Call Outcome" (its choices those three details again) and "Follow Up Needed"
    (one of that outcome's own choices). A new detail is the same as one that exists when
    their labels share a word that names what is recorded ("Call Outcome" / "Interaction
    Outcome"), when half its choices are choices of one detail already there, or when its
    label is itself a choice of one ("Follow Up Needed" beside a "Follow-up required"
    choice), since that answer is read off the other detail.
    """
    label = content_words(candidate.label)
    mine = {normalise(v) for v in candidate.enum_values or []}
    for other in fields:
        if label & content_words(other.label):
            return True
        theirs = [normalise(v) for v in other.enum_values or []]
        if mine and len(mine & set(theirs)) * 2 >= len(mine):
            return True
        if label and any(label <= content_words(choice) for choice in other.enum_values or []):
            return True
    return False


_DIGITS: Final = re.compile(r"\d+")


def figures(text: str) -> set[int]:
    """The numbers written in digits in `text`, by value, so "09:00" holds the 9 an answer's
    "9 am" says. Any script's digits count."""
    return {int(run) for run in _DIGITS.findall(text.replace(",", ""))}


def clip_words(value: object, limit: int) -> str:
    """`value` on one line, cut at the last whole word within `limit` characters, so a cut
    never leaves part of a number or a word behind."""
    words = " ".join(str(value or "").split())
    if len(words) <= limit:
        return words
    return words[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")


__all__ = [
    "GENERIC_WORDS",
    "MAX_LABEL_WORDS",
    "asks_sensitive",
    "carries_personal_data",
    "clip_words",
    "content_words",
    "distinct",
    "figures",
    "is_filler",
    "normalise",
    "restates",
    "same_detail",
    "too_wordy",
]
