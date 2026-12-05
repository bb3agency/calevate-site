"""Stored keys in the words an owner reads, for what Pip's client read tools hand the model.

A tool result is what the model repeats, so a key in it (`no_answer`, `call_back_booked`,
`hot`) is a key in the owner's answer. Each map here is the server's twin of a screen's own:
the call words are `crm.export_words` (itself the twin of `apps/web/src/lib/callReview.ts`),
the campaign contact words are `CampaignResults.tsx` OUTCOME_WORDS, and the stage names are
the business's own (`crm.stage_labels`, D-1067), applied where the stage is rendered.
"""

from __future__ import annotations

from typing import Final

from apps.api.crm import export_words
from apps.api.crm.service import NOT_PLACED_WORDS

#: `campaigns.results.ContactOutcome`, as the campaign's results screen words it.
CONTACT_OUTCOME_WORDS: Final[dict[str, str]] = {
    "connected": "Spoke to the agent",
    "no_answer": "No answer",
    "busy": "Busy",
    "voicemail": "Voicemail",
    "failed": "Call failed",
    "do_not_call": "Do not call",
    "calling": "Being called now",
    "not_called": "Not called yet",
}

DIRECTION_WORDS: Final[dict[str, str]] = {"inbound": "incoming", "outbound": "outgoing"}


def words_of(key: str | None) -> str:
    """A key nobody mapped, in words: `call_back_booked` reads "Call back booked"."""
    if not key:
        return ""
    spaced = key.replace("_", " ")
    return spaced[:1].upper() + spaced[1:]


def contact_outcome(key: str) -> str:
    return CONTACT_OUTCOME_WORDS.get(key) or words_of(key)


def direction(key: str | None) -> str:
    return DIRECTION_WORDS.get(key or "") or words_of(key)


def call_status(key: str | None) -> str:
    return export_words.call_status(key) or ""


def call_outcome(key: str | None) -> str:
    return export_words.call_outcome(key) or ""


def lead_source(key: str | None) -> str:
    return export_words.lead_source(key) or "unknown"


def not_placed(key: str | None) -> str | None:
    """Why a held call was never placed, in the call page's sentence (D-842)."""
    return NOT_PLACED_WORDS.get(key or "")


__all__ = [
    "CONTACT_OUTCOME_WORDS",
    "DIRECTION_WORDS",
    "call_outcome",
    "call_status",
    "contact_outcome",
    "direction",
    "lead_source",
    "not_placed",
    "words_of",
]
