"""The founder's edits to the words the call checks listen for (G-C2) and to the lines of
Ops > How agents speak (D-1119), and the refresh that installs them into
`whyb_shared.call_words` and `whyb_shared.spoken_lines` in every API and worker process.

One append-only table (`ops/models.CallWordRevision`). The newest revision of each entry is
in force; a NULL value puts the shipped entry back. `version()` is the row count with the
newest `seq`.

HOW AN EDIT REACHES A RUNNING CHECK. `whyb_shared` cannot import this, and the checks run
synchronously inside the post-call pipeline, so each process holds the entries in memory and
refreshes them off the request path: `refresh_call_words` rides `ops/pricing_snapshot`'s
30-second poll, which the API and the worker both start, and reads `version()` before
deciding whether to read anything else. `call_words.install` then bumps the
process's generation, and each check's `Live` rebuilds its pattern the next time it is used.
The saving route also refreshes its own process after commit.

One table and one refresh for both, because a saved line is the same record: a key, what the
founder wrote, who and when. A line's key starts `voice_lines.`, which no word list's does.

A third kind of row is never installed: the founder's decision on a line in the language review
(`ops/line_review`), keyed `line_review.`, which waits there until the language is published.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared import call_words, spoken_lines

from apps.api.core.logging import get_logger
from apps.api.db.session import untenanted_session

log = get_logger(__name__)

#: How many past revisions the editor shows for one entry.
HISTORY_LIMIT = 20

#: What the key of a line starts with: `voice_lines.<line>.<language tag>`.
LINES: Final = "voice_lines."

#: What the key of a decision on a line starts with: `line_review.<line>.<language tag>`.
LINE_REVIEWS: Final = "line_review."

#: The `version()` this process installed, or None before the first read.
_installed: tuple[int, int] | None = None


@dataclass(frozen=True, slots=True)
class Revision:
    seq: int
    key: str
    #: None when this revision put the shipped entry back.
    value: Any
    note: str | None
    created_by: UUID
    created_at: datetime


_COLUMNS = "seq, entry_key, value, note, created_by, created_at"


def _revision(row: Any) -> Revision:
    return Revision(
        seq=int(row[0]),
        key=str(row[1]),
        value=row[2],
        note=row[3],
        created_by=row[4],
        created_at=row[5],
    )


async def latest(session: AsyncSession) -> dict[str, Revision]:
    """The newest revision of every word list and every line that has one."""
    rows = (
        await session.execute(
            text(
                f"SELECT DISTINCT ON (entry_key) {_COLUMNS} FROM call_word_revisions "
                "ORDER BY entry_key, seq DESC"
            )
        )
    ).all()
    return {str(r[1]): _revision(r) for r in rows}


async def history(session: AsyncSession, *, key: str) -> list[Revision]:
    rows = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM call_word_revisions WHERE entry_key = :key "
                "ORDER BY seq DESC LIMIT :limit"
            ),
            {"key": key, "limit": HISTORY_LIMIT},
        )
    ).all()
    return [_revision(r) for r in rows]


async def version(session: AsyncSession) -> tuple[int, int]:
    """`(revisions, newest seq)`, `(0, 0)` when nothing was ever edited.

    The newest `seq` alone is not a version: an identity value is taken at INSERT, so a save
    holding seq 5 can commit after one holding seq 6, and a process that installed at 6
    would never see 5. The table is append-only, so every committed save moves the count.
    """
    row = (
        await session.execute(
            text("SELECT count(*), coalesce(max(seq), 0) FROM call_word_revisions")
        )
    ).one()
    return int(row[0]), int(row[1])


async def add_revision(
    session: AsyncSession, *, key: str, value: Any, note: str | None, actor_id: UUID
) -> Revision:
    row = (
        await session.execute(
            text(
                "INSERT INTO call_word_revisions (entry_key, value, note, created_by) "
                "VALUES (:key, CAST(:value AS jsonb), :note, :by) "
                f"RETURNING {_COLUMNS}"
            ),
            {
                "key": key,
                "value": None if value is None else json.dumps(value, ensure_ascii=False),
                "note": note,
                "by": actor_id,
            },
        )
    ).one()
    return _revision(row)


def overrides(revisions: dict[str, Revision]) -> dict[str, Any]:
    """The word lists the console holds in place of the file's."""
    return {
        key: r.value
        for key, r in revisions.items()
        if r.value is not None and not key.startswith((LINES, LINE_REVIEWS))
    }


def line_key(line: str, language: str) -> str:
    return f"{LINES}{line}.{language}"


def line_review_key(line: str, language: str) -> str:
    return f"{LINE_REVIEWS}{line}.{language}"


def line_decision(revisions: dict[str, Revision], line: str, language: str) -> Revision | None:
    """The review's decision on a line, while it stands: not undone, and newer than the last time
    the line was saved on its own, which replaces it."""
    decision = revisions.get(line_review_key(line, language))
    saved = revisions.get(line_key(line, language))
    if decision is None or decision.value is None:
        return None
    return decision if saved is None or decision.seq > saved.seq else None


def written_lines(revisions: dict[str, Revision]) -> dict[tuple[str, str], str]:
    """The founder's lines in place of the file's, by (line, language)."""
    written: dict[tuple[str, str], str] = {}
    for key, r in revisions.items():
        if r.value is not None and key.startswith(LINES):
            line, _, language = key.removeprefix(LINES).partition(".")
            written[line, language] = str(r.value)
    return written


async def refresh_call_words() -> None:
    """Install the newest entries in this process if they changed. Never raises: a store this
    process cannot read keeps what is installed (the file alone on a cold start), and the
    failure is logged."""
    global _installed
    try:
        async with untenanted_session() as session:
            newest = await version(session)
            if newest == _installed:
                return
            revisions = await latest(session)
    except Exception as exc:
        log.error("call_words_refresh_failed", extra={"error": type(exc).__name__})
        return
    entries, lines = overrides(revisions), written_lines(revisions)
    call_words.install(entries)
    spoken_lines.install(lines)
    _installed = newest
    log.info(
        "call_words_installed",
        extra={
            "revision": newest[1],
            "revisions": newest[0],
            "entries": len(entries),
            "lines": len(lines),
        },
    )


def reset_for_test() -> None:
    """Forget what was installed, so the next refresh reads the store again."""
    global _installed
    _installed = None
    call_words.install(None)
    spoken_lines.install(None)


__all__ = [
    "HISTORY_LIMIT",
    "LINES",
    "LINE_REVIEWS",
    "Revision",
    "add_revision",
    "history",
    "latest",
    "line_decision",
    "line_key",
    "line_review_key",
    "overrides",
    "refresh_call_words",
    "reset_for_test",
    "version",
    "written_lines",
]
