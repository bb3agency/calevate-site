"""What each column of a contact file holds, as the business's owner last chose it.

A contact file is whatever sheet the business keeps: "Mobile No", "Farmer name", "Village",
"Plot size" for one, "Customer", "Contact", "Model" for another. The screen guesses which
column is the phone and which the name (`campaigns/contactList.ts`), and the owner says what
each column really holds: the phone, the name, a detail the agent may use, or nothing to
keep. That choice is saved here, per business, by the column's folded header, so the next
file from the same sheet opens with the same choices and nobody re-maps a weekly export.

Stored on `organizations.contact_import_columns` as `[[folded header, role], ...]`, newest
choice last, at most `MAX_SAVED_COLUMNS`: a business with many sheets keeps the columns it
used most recently rather than every header it ever uploaded. An array rather than an object
because `jsonb` does not keep an object's key order, and the order is what decides which
headers fall off the end.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Final, Literal, get_args
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

ColumnRole = Literal["phone", "name", "detail", "skip"]
ROLES: Final[frozenset[str]] = frozenset(get_args(ColumnRole))

#: A column header as long as a campaign variable name may be (`campaigns/routes.ContactIn`).
HEADER_MAX_CHARS: Final = 128
#: Headers remembered per business.
MAX_SAVED_COLUMNS: Final = 100
#: Columns one save may name: a file holds the phone, the name and at most ten details,
#: and the rest of a wide sheet is left out.
MAX_COLUMNS_PER_SAVE: Final = 60

#: The web's `headerWords` separators, the closing quote written as an escape.
_SEPARATORS: Final = re.compile("[_\\-./:'\u2019]+")


def fold(header: str) -> str:
    """A header as it is matched: lower case, separators as single spaces, so "Mobile_No "
    and "mobile no" are one column. The web's `headerWords` folds the same way."""
    return " ".join(_SEPARATORS.sub(" ", header.lower()).split())[:HEADER_MAX_CHARS]


def _pairs(raw: object) -> Iterable[tuple[object, object]]:
    if isinstance(raw, Mapping):
        return raw.items()
    if isinstance(raw, list):
        return ((item[0], item[1]) for item in raw if isinstance(item, list) and len(item) == 2)
    return ()


def clean_columns(raw: object) -> dict[str, ColumnRole]:
    """The stored pairs (or a map) as an ordered map, anything malformed dropped, a header
    seen twice kept at its later place, cut to the newest `MAX_SAVED_COLUMNS`."""
    out: dict[str, ColumnRole] = {}
    for header, role in _pairs(raw):
        key = fold(header) if isinstance(header, str) else ""
        if key and isinstance(role, str) and role in ROLES:
            out.pop(key, None)
            out[key] = role  # type: ignore[assignment]
    return dict(list(out.items())[-MAX_SAVED_COLUMNS:])


def merged(
    saved: Mapping[str, ColumnRole], chosen: Iterable[tuple[str, ColumnRole]]
) -> dict[str, ColumnRole]:
    """The saved map with this file's choices on top, each moved to the newest end."""
    out = dict(saved)
    for header, role in chosen:
        key = fold(header)
        if not key:
            continue
        out.pop(key, None)
        out[key] = role
    return clean_columns(out)


async def read_columns(session: AsyncSession, *, tenant_id: UUID) -> dict[str, ColumnRole]:
    raw = (
        await session.execute(
            text("SELECT contact_import_columns FROM organizations WHERE id = :tid"),
            {"tid": tenant_id},
        )
    ).scalar()
    return clean_columns(raw)


async def save_columns(
    session: AsyncSession, *, tenant_id: UUID, chosen: Iterable[tuple[str, ColumnRole]]
) -> dict[str, ColumnRole]:
    """Merge one file's choices into the business's saved columns, under a row lock so two
    imports at once keep both files' choices."""
    raw = (
        await session.execute(
            text("SELECT contact_import_columns FROM organizations WHERE id = :tid FOR UPDATE"),
            {"tid": tenant_id},
        )
    ).scalar()
    columns = merged(clean_columns(raw), chosen)
    await session.execute(
        text(
            "UPDATE organizations SET contact_import_columns = CAST(:cols AS jsonb), "
            "updated_at = now() WHERE id = :tid"
        ),
        {"tid": tenant_id, "cols": json.dumps([[h, role] for h, role in columns.items()])},
    )
    return columns


__all__ = [
    "HEADER_MAX_CHARS",
    "MAX_COLUMNS_PER_SAVE",
    "MAX_SAVED_COLUMNS",
    "ROLES",
    "ColumnRole",
    "clean_columns",
    "fold",
    "merged",
    "read_columns",
    "save_columns",
]
