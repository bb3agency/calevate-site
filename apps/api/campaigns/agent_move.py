"""Giving an Inbound line or a campaign another agent's voice, or its agent another name,
with the script it owns.

The holder owns its script (D-992), so the body stays as the owner wrote it. Two things in it
belong to the voice, and they follow the new agent:

* the language. The script is written in the language its calls are held in: the holder's
  own (a campaign's override, D-994) or else its agent's main one. A move to an agent whose
  calls would be held in another language is refused, rather than leaving a Telugu script on
  an agent that answers in English.
* the name it gives. It is replaced where the openings and the identity section say the old
  agent's name, and in the notice writer's record beside each opening (D-971), so the words woven to
  say the notices still count and an Undo does not bring the old name back. Never inside the
  business's own name: "Lakshmi Textiles" stays when its agent Lakshmi is replaced.

The caller saves the renamed script through the holder's own save and queues the notice
weave (`agents/opening_notices.queue_holder_opening_notices`), which rewrites any opening
that does not now say the account's notices in its own words. An agent given a new name does
the same to every open line and campaign in its voice (`follow_rename`).
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from typing import Final, Literal
from uuid import UUID

from calevate_shared.call_script import CallScript
from calevate_shared.opening_notices import OpeningNotices
from pydantic import ValidationError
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


#: The open lines and campaigns in one agent's voice. RLS scopes both to the tenant.
_HOLDERS_SQL: Final = (
    "SELECT 'line' AS kind, id, script, script_proposal, NULL AS opening_b FROM inbound_lines "
    "WHERE agent_id = :a AND archived_at IS NULL "
    "UNION ALL SELECT 'campaign', id, script, script_proposal, opening_b FROM campaigns "
    "WHERE agent_id = :a AND archived_at IS NULL ORDER BY 1, 2"
)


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
    """`script` with its openings and identity naming `new_name` where they named `old_name`,
    outside the `business` name, or None when neither named it, or when the longer name does
    not fit the script."""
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
    identity = renamed(script.identity, old=old, new=new, keep=keep)
    if identity != script.identity:
        update["identity"] = identity
    if not update:
        return None
    try:
        return CallScript.model_validate(script.model_copy(update=update).model_dump())
    except ValidationError:
        return None


async def follow_rename(
    session: AsyncSession, *, tenant_id: UUID, agent_id: UUID, old_name: str, new_name: str
) -> None:
    """Make every open line and campaign in the agent's voice give its new name, a second
    opening under test included. Their scripts are theirs (D-992), so the agent's own rename
    reaches none of them: the call would give the new name in its AI notice and the old one in
    the opening after it. A written draft waiting for the owner follows too, or keeping it
    would bring the old name back. In the rename's transaction, before it puts them live
    again."""
    from apps.api.agents.opening_notices import HolderKind, queue_holder_opening_notices
    from apps.api.campaigns import workspace
    from apps.api.inbound import lines

    business = (await read_voice(session, agent_id)).business

    def named_anew(raw: object) -> CallScript | None:
        if not isinstance(raw, dict):
            return None
        return follow_agent_name(
            CallScript.model_validate(raw), old_name=old_name, new_name=new_name, business=business
        )

    rows = (await session.execute(text(_HOLDERS_SQL), {"a": agent_id})).all()
    for row in rows:
        kind: HolderKind = "campaign" if row.kind == "campaign" else "line"
        holder_id = UUID(str(row.id))
        if row.opening_b:
            await session.execute(
                text("UPDATE campaigns SET opening_b = :b WHERE id = :h"),
                {
                    "b": renamed(
                        row.opening_b,
                        old=old_name.strip(),
                        new=new_name.strip(),
                        keep=(business.strip(),),
                    ),
                    "h": holder_id,
                },
            )
        proposal = row.script_proposal if isinstance(row.script_proposal, dict) else {}
        drafted = {
            key: fresh.model_dump(mode="json")
            for key in ("script", "base_script")
            if (fresh := named_anew(proposal.get(key))) is not None
        }
        if drafted:
            await session.execute(
                text(
                    f"UPDATE {'campaigns' if kind == 'campaign' else 'inbound_lines'} "
                    "SET script_proposal = script_proposal || CAST(:p AS jsonb) WHERE id = :h"
                ),
                {"p": json.dumps(drafted), "h": holder_id},
            )
        script = named_anew(row.script)
        if script is None:
            continue
        reason = f"The script now gives the agent's new name, {new_name.strip()}."
        if kind == "campaign":
            await workspace.save_script(session, holder_id, script, author="system", reason=reason)
        else:
            await lines.save_script(session, holder_id, script, author="system", reason=reason)
        await queue_holder_opening_notices(
            session, tenant_id=tenant_id, kind=kind, holder_id=holder_id
        )


def moved_reason(new_name: str) -> str:
    """The note on the script version a move saves, shown in the script's history."""
    return f"The opening now introduces {new_name.strip()}, the new agent."


__all__ = [
    "LANGUAGE_UNSPOKEN",
    "Voice",
    "follow_agent_name",
    "follow_rename",
    "moved_reason",
    "read_voice",
    "refuse_unspoken_script",
    "renamed",
]
