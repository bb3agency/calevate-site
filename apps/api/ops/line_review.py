"""The lines callers hear, as the language review decides them (D-1137).

A line saved on its own (`ops/voice_lines_routes`) reaches callers at once. Inside the review a
decision waits with the rest of the language until it is published, so it is kept under a key of
its own in the same append-only table (`call_words_store.LINE_REVIEWS`), which nothing installs.
Publishing writes the decided words as ordinary saved lines, in the publication's transaction.

The other home for a waiting line, a kind of its own in `spoken_style_revisions`, was refused: the
table's CHECK names its kinds, and a release rolled back to the one before could not read it.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared import spoken_lines, voice_lines

from apps.api.ops import call_words_store as store
from apps.api.ops.voice_lines_routes import (
    CallLineKey,
    VoiceLineOut,
    line_languages,
    line_row,
    line_use,
)


@dataclass(frozen=True, slots=True)
class LineItem:
    line: CallLineKey
    #: When it is said, in English.
    use: str
    #: What callers hear now, and where that comes from.
    now: VoiceLineOut
    #: The words decided: a change that waits, else what callers hear.
    text: str
    approved: bool
    #: Publishing would change what is saved for this line.
    unpublished: bool
    #: The newest decision, which an undo names.
    revision: int | None


def line_items(revisions: dict[str, store.Revision], tag: str) -> list[LineItem]:
    """Every fixed line of ours in one language. A line the voice platform asks in its own words
    has no words of ours to judge, so it is not here."""
    items: list[LineItem] = []
    for line in (*spoken_lines.AGENT_LINE_KEYS, *voice_lines.LINE_KEYS):
        row = next((r for r in line_languages(line) if r.bcp47 == tag), None)
        if row is None:
            continue
        now = line_row(line, row, revisions, offered=True)
        if now.source != "platform":
            items.append(_item(line, now, revisions))
    return items


def _item(line: CallLineKey, now: VoiceLineOut, revisions: dict[str, store.Revision]) -> LineItem:
    newest = revisions.get(store.line_review_key(line, now.language))
    decision = store.line_decision(revisions, line, now.language)
    text, approved, unpublished = now.said, now.source == "written", False
    if decision is not None:
        words = str(decision.value["text"])
        if decision.value["kept"]:
            # Keeping is of these words: when a release changes them, they are asked about again.
            approved = approved or words == now.said
            # A machine's draft he kept is saved as his own; a line that already is his, or ours
            # in English, is left to follow the file.
            unpublished = approved and now.source == "draft"
        else:
            text, approved, unpublished = words, True, words != now.said
    return LineItem(
        line=line,
        use=line_use(line),
        now=now,
        text=text,
        approved=approved,
        unpublished=unpublished,
        revision=newest.seq if newest is not None else None,
    )


async def decide(
    session: AsyncSession, *, line: str, tag: str, text: str, kept: bool, actor_id: UUID
) -> int:
    """Record a decision on a line. Callers hear nothing new until the language is published."""
    revision = await store.add_revision(
        session,
        key=store.line_review_key(line, tag),
        value={"text": text, "kept": kept},
        note=None,
        actor_id=actor_id,
    )
    return revision.seq


async def undo(
    session: AsyncSession, *, line: str, tag: str, revision: int | None, actor_id: UUID
) -> int | None:
    """Take back the newest decision on a line, which must still be `revision`; None when it is
    not. The earlier decision stands again unless the line was saved after it."""
    key = store.line_review_key(line, tag)
    decisions = await store.history(session, key=key)
    if not decisions or decisions[0].seq != revision:
        return None
    saved = await store.history(session, key=store.line_key(line, tag))
    earlier = decisions[1] if len(decisions) > 1 else None
    stands = earlier is not None and (not saved or earlier.seq > saved[0].seq)
    back = await store.add_revision(
        session,
        key=key,
        value=earlier.value if earlier is not None and stands else None,
        note=None,
        actor_id=actor_id,
    )
    return back.seq


async def publish_lines(session: AsyncSession, *, tag: str, actor_id: UUID) -> list[str]:
    """Save every waiting line of a language as what callers hear. Returns the lines saved."""
    waiting = [i for i in line_items(await store.latest(session), tag) if i.unpublished]
    for item in waiting:
        await store.add_revision(
            session,
            key=store.line_key(item.line, tag),
            value=item.text,
            note=None,
            actor_id=actor_id,
        )
    return [item.line for item in waiting]


__all__ = ["LineItem", "decide", "line_items", "publish_lines", "undo"]
