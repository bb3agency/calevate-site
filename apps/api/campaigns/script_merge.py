"""A script saved over one that moved while it was being written.

A save carries the whole script, and the stored one changes under an open editor: Pip's passes
repair lines and add outcomes minutes after a save, and a colleague can have the same page
open. Writing the sent copy over it put their changes back to what they were. The save says
which script it was edited from, so only what this person changed is applied to the script as
it is now. Refusing every save that met a newer script was the alternative: Pip's passes run
after nearly every save, so it would have refused most second edits.

Where both changed the same words, the later writer wins over Pip's own passes (they run again
after the save) and a person's words are never replaced unseen: the save is refused.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final, Literal
from uuid import UUID

from calevate_shared.call_script import CallScript
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.campaigns.script_history import HolderKind
from apps.api.core.errors import ProblemError

#: What names one entry of a list, so entries are matched by it and not by position.
_KEYS: Final = ("id", "step")
_GONE: Final = object()

_CURRENT: Final[dict[HolderKind, str]] = {
    "campaign": "SELECT script FROM campaigns WHERE id = :h AND archived_at IS NULL FOR UPDATE",
    "line": "SELECT script FROM inbound_lines WHERE id = :h AND archived_at IS NULL FOR UPDATE",
}


def _person_since_sql(column: Literal["campaign_id", "inbound_line_id"]) -> str:
    """Whether a person (other than `me`) saved a version after the one this was edited from.
    A version that is no longer kept counts as one: what came after it is not known. With no
    script to start from, any version a person saved is one."""
    return (
        "WITH base AS (SELECT created_at, id FROM script_versions "
        f"WHERE {column} = :h AND script = CAST(:base AS jsonb) "
        "ORDER BY created_at DESC, id DESC LIMIT 1) "
        "SELECT (CAST(:base AS jsonb) IS NOT NULL AND NOT EXISTS (SELECT 1 FROM base)) "
        "OR EXISTS (SELECT 1 FROM script_versions v LEFT JOIN base ON true "
        f"WHERE v.{column} = :h AND v.made_by IS NOT NULL "
        "AND v.made_by IS DISTINCT FROM CAST(:me AS uuid) "
        "AND (base.id IS NULL OR (v.created_at, v.id) > (base.created_at, base.id)))"
    )


_PERSON_SINCE: Final[dict[HolderKind, str]] = {
    "campaign": _person_since_sql("campaign_id"),
    "line": _person_since_sql("inbound_line_id"),
}


def _keyed(*lists: Any) -> str | None:
    """The key every entry of all three lists has once, or None: then the list is one value."""
    for key in _KEYS:
        if all(
            isinstance(items, list)
            and all(isinstance(item, dict) and item.get(key) for item in items)
            and len({item[key] for item in items}) == len(items)
            for items in lists
        ) and any(lists):
            return key
    return None


def _merge(base: Any, mine: Any, theirs: Any, clashes: list[str], path: str) -> Any:
    if mine == theirs or theirs == base:
        return mine
    if mine == base:
        return theirs
    if isinstance(base, dict) and isinstance(mine, dict) and isinstance(theirs, dict):
        return _merge_maps(base, mine, theirs, clashes, path)
    key = _keyed(base, mine, theirs)
    if key is not None:
        return _merge_entries(base, mine, theirs, key, clashes, path)
    clashes.append(path)
    return mine


def _merge_maps(
    base: Mapping[str, Any],
    mine: Mapping[str, Any],
    theirs: Mapping[str, Any],
    clashes: list[str],
    path: str,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in dict.fromkeys((*mine, *theirs)):
        value = _merge(
            base.get(name, _GONE),
            mine.get(name, _GONE),
            theirs.get(name, _GONE),
            clashes,
            f"{path}.{name}",
        )
        if value is not _GONE:
            out[name] = value
    return out


def _merge_entries(
    base: Sequence[Any],
    mine: Sequence[Any],
    theirs: Sequence[Any],
    key: str,
    clashes: list[str],
    path: str,
) -> list[Any]:
    """Matched by `key`. The order is whoever's changed it, mine if both did; an entry only the
    other side added follows the entry it was put after."""
    maps = [{item[key]: item for item in side} for side in (base, mine, theirs)]
    merged = _merge_maps(maps[0], maps[1], maps[2], clashes, path)
    orders = [[item[key] for item in side] for side in (base, mine, theirs)]
    first, second = (orders[2], orders[1]) if orders[1] == orders[0] else (orders[1], orders[2])
    order = [entry for entry in first if entry in merged]
    for index, entry in enumerate(second):
        if entry in merged and entry not in order:
            before = next((e for e in reversed(second[:index]) if e in order), None)
            order.insert(0 if before is None else order.index(before) + 1, entry)
    return [merged[entry] for entry in order]


def three_way(
    base: CallScript, mine: CallScript, theirs: CallScript
) -> tuple[CallScript | None, bool]:
    """`theirs` with what `mine` changed from `base`, and whether both changed the same words
    (mine is taken there). None when the two do not make one script: a step one side links to
    and the other removed."""
    clashes: list[str] = []
    merged = _merge(
        base.model_dump(mode="json"),
        mine.model_dump(mode="json"),
        theirs.model_dump(mode="json"),
        clashes,
        "script",
    )
    try:
        return CallScript.model_validate(merged), bool(clashes)
    except ValidationError:
        return None, True


async def onto_current(
    session: AsyncSession,
    kind: HolderKind,
    holder_id: UUID,
    script: CallScript,
    *,
    edited_from: CallScript | None,
    saved_by: UUID | None,
) -> CallScript:
    """`script` as it is to be stored, the holder's row locked until the save commits.
    `edited_from` None is a first script or a caller that replaces it whole."""
    raw = (await session.execute(text(_CURRENT[kind]), {"h": holder_id})).scalar()
    if raw is None or edited_from is None:
        return script
    current = CallScript.model_validate(raw)
    if current == edited_from:
        return script
    merged, clash = three_way(edited_from, script, current)
    if clash and await _person_since(session, kind, holder_id, edited_from, saved_by):
        raise ProblemError.conflict(
            "script_changed",
            "The same part of this script was changed while you were editing it.",
            remediation="Copy your words, reload the page, then make your change again.",
        )
    return script if merged is None else merged


async def draft_onto_current(
    session: AsyncSession,
    kind: HolderKind,
    holder_id: UUID,
    draft: CallScript,
    *,
    written_from: CallScript | None,
) -> CallScript:
    """A draft Pip wrote, kept as it is, over a script its owner may have edited since Pip
    started. Their own words count as a person's here: keeping a draft is not asking for them
    to go."""
    raw = (await session.execute(text(_CURRENT[kind]), {"h": holder_id})).scalar()
    if raw is None:
        return draft
    current = CallScript.model_validate(raw)
    if current == written_from:
        return draft
    merged, clash = three_way(written_from or CallScript(), draft, current)
    if clash and await _person_since(session, kind, holder_id, written_from, None):
        raise ProblemError.conflict(
            "script_changed",
            "The script was changed in the same place after Pip started writing.",
            remediation="Choose Review part by part, or discard this draft and ask again.",
        )
    return draft if merged is None or written_from is None else merged


async def _person_since(
    session: AsyncSession,
    kind: HolderKind,
    holder_id: UUID,
    base: CallScript | None,
    me: UUID | None,
) -> bool:
    return bool(
        (
            await session.execute(
                text(_PERSON_SINCE[kind]),
                {
                    "h": holder_id,
                    "base": None if base is None else base.model_dump_json(),
                    "me": me,
                },
            )
        ).scalar()
    )


__all__ = ["draft_onto_current", "onto_current", "three_way"]
