"""Giving an Inbound line or a campaign another agent's voice, with the script it owns.

The holder owns its script (D-992), so the body stays as the owner wrote it. Two things in it
belong to the voice, and they follow the new agent:

* the language. The script is written in the language its calls are held in: the holder's
  own (a campaign's override, D-994) or else its agent's main one. A move to an agent whose
  calls would be held in another language is refused, rather than leaving a Telugu script on
  an agent that answers in English.
* the name the openings introduce. It is replaced where the openings say the old agent's
  name, and in the notice writer's record beside each opening (D-971), so the words woven to
  say the notices still count and an Undo does not bring the old name back. Never inside the
  business's own name: "Lakshmi Textiles" stays when its agent Lakshmi is replaced.

The caller saves the renamed script through the holder's own save and queues the notice
weave (`agents/opening_notices.queue_holder_opening_notices`), which rewrites any opening
that does not now say the account's notices in its own words.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Final, Literal
from uuid import UUID

from calevate_shared.call_script import CallScript
from calevate_shared.opening_notices import OpeningNotices
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.languages import LANGUAGE_LABELS
from apps.api.core.errors import ProblemError

#: The 422 code for a move to an agent that does not hold calls in the script's language.
LANGUAGE_UNSPOKEN: Final = "holder_agent_language_unspoken"

#: Each opening and the notice writer's record of it.
_OPENINGS: Final = (
    ("opening_line", "opening_notices"),
    ("outbound_opening_line", "outbound_opening_notices"),
)
_RECORD_FIELDS: Final = ("line", "ai", "recording", "before", "kept_own")


@dataclass(frozen=True, slots=True)
class Voice:
    name: str
    #: The agent's main language: the one its calls are held in.
    language: str
    #: The account's business name, which a rename leaves whole.
    business: str = ""


async def read_voice(session: AsyncSession, agent_id: UUID) -> Voice:
    row = (
        await session.execute(
            text(
                "SELECT a.name, a.language_primary, o.name AS business FROM agents a "
                "JOIN organizations o ON o.id = a.tenant_id WHERE a.id = :a"
            ),
            {"a": agent_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Agent")
    return Voice(
        name=str(row.name), language=str(row.language_primary), business=str(row.business or "")
    )


def refuse_unspoken_script(
    *, script_language: str, new_language: str, noun: Literal["line", "campaign"]
) -> None:
    """Refuse a move that would hold the calls in another language than the script's. No name
    is put in the sentence: it reaches Pip too, and an agent's name is client-written text."""
    if script_language == new_language:
        return
    said = LANGUAGE_LABELS.get(script_language, script_language)
    remedy = (
        f"Pick an agent who speaks {said}, or change this campaign's language to "
        f"{LANGUAGE_LABELS.get(new_language, new_language)} first."
        if noun == "campaign"
        else f"Pick an agent who speaks {said}, or change that agent's main language to "
        f"{said} first."
    )
    raise ProblemError.business_rule(
        LANGUAGE_UNSPOKEN,
        f"This {noun}'s script is in {said}, and the agent you picked holds its calls in "
        f"{LANGUAGE_LABELS.get(new_language, new_language)}.",
        remediation=remedy,
    )


def _joins(char: str) -> bool:
    """Is `char` part of a word: a letter, a digit or a combining sign? `\\b` is not used,
    because Python's `\\w` leaves out the vowel signs of Telugu and Hindi names."""
    return char.isalnum() or unicodedata.category(char).startswith("M")


def _kept_spans(words: str, keep: tuple[str, ...]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for name in (k for k in keep if k):
        at = 0
        while (found := words.find(name, at)) != -1:
            spans.append((found, found + len(name)))
            at = found + len(name)
    return spans


def renamed(words: str, *, old: str, new: str, keep: tuple[str, ...] = ()) -> str:
    """`words` with every whole-word `old` said as `new`, except inside a `keep` name."""
    if not old or old == new:
        return words
    kept = _kept_spans(words, keep)
    out: list[str] = []
    at = 0
    while (found := words.find(old, at)) != -1:
        end = found + len(old)
        whole = (found == 0 or not _joins(words[found - 1])) and (
            end == len(words) or not _joins(words[end])
        )
        inside = any(start <= found and end <= stop for start, stop in kept)
        out.append(words[at:found])
        out.append(new if whole and not inside else old)
        at = end
    out.append(words[at:])
    return "".join(out)


def follow_agent_name(
    script: CallScript, *, old_name: str, new_name: str, business: str = ""
) -> CallScript | None:
    """`script` with its openings naming `new_name` where they named `old_name`, outside the
    `business` name, or None when no opening named it."""
    old, new = old_name.strip(), new_name.strip()
    keep = (business.strip(),)
    update: dict[str, str | OpeningNotices] = {}
    for field, record_field in _OPENINGS:
        line = str(getattr(script, field))
        fresh = renamed(line, old=old, new=new, keep=keep)
        if fresh == line:
            continue
        record: OpeningNotices = getattr(script, record_field)
        update[field] = fresh
        update[record_field] = record.model_copy(
            update={
                key: renamed(getattr(record, key), old=old, new=new, keep=keep)
                for key in _RECORD_FIELDS
            }
        )
    return script.model_copy(update=update) if update else None


def moved_reason(new_name: str) -> str:
    """The note on the script version a move saves, shown in the script's history."""
    return f"The opening now introduces {new_name.strip()}, the new agent."


__all__ = [
    "LANGUAGE_UNSPOKEN",
    "Voice",
    "follow_agent_name",
    "moved_reason",
    "read_voice",
    "refuse_unspoken_script",
    "renamed",
]
