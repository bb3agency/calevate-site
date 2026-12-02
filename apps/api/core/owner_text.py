"""How a stored value is written in a message a business owner reads outside the dashboard.

Emails, WhatsApp variables, phone alerts, bell and Needs-attention titles and the daily
summary are read away from the screen that would explain a stored key, so each value is
put into the owner's words here, once, rather than by each producer:

- an instant as an IST date and time with the zone named (D-709), never ISO or UTC;
- a billing month (`YYYY-MM`) as "December 2026";
- a configured key with no label of its own ("preferred_time") as "Preferred time";
- a missing value as the producer's own words ("not captured"), never "None" or "null".

`tests/owner_messages_guard_test.py` renders every producer with fixture data and refuses
uuids, snake_case keys, ISO times, empty placeholders and provider names in what it sends.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Final

from calevate_shared.calling_window import IST

#: Values that mean "nothing here" however they reached the message: a Python None turned
#: into text, a JSON null, a JavaScript undefined.
_EMPTY_WORDS: Final[frozenset[str]] = frozenset({"", "none", "null", "undefined", "nan"})

_KEY_SEPARATORS: Final = re.compile(r"[_.\s]+")
_MONTH: Final = re.compile(r"^(\d{4})-(\d{2})$")


def ist_moment(instant: datetime) -> str:
    """`10 Oct 2026, 10:58 pm IST`, the zone named because the reader may not be in India."""
    local = instant.astimezone(IST)
    stamp = local.strftime("%d %b %Y, %I:%M %p")
    return f"{stamp[:-2]}{stamp[-2:].lower()} IST"


def ist_day(value: datetime | date) -> str:
    """`10 Oct 2026`: an instant's IST calendar day, or a date as it stands."""
    day = value.astimezone(IST).date() if isinstance(value, datetime) else value
    return f"{day.day} {day:%b %Y}"


def month_words(period: str) -> str:
    """A billing month `2026-12` as `December 2026`; any other text as it came."""
    match = _MONTH.match(period.strip())
    if match is None:
        return period
    year, month = int(match.group(1)), int(match.group(2))
    if not 1 <= month <= 12:
        return period
    return f"{date(year, month, 1):%B} {year}"


def key_words(key: str) -> str:
    """A configured key that reached a message without its label, as words:
    `preferred_time` -> `Preferred time`. The label is always preferred; this is the floor
    under it, so a stored key never reaches an owner as itself."""
    words = _KEY_SEPARATORS.sub(" ", key).strip()
    return words[:1].upper() + words[1:]


def label_or_key(label: object, key: object) -> str:
    """The owner's label when there is one, else the key in words, else empty."""
    shown = shown_or(label, "")
    if shown:
        return shown
    raw = shown_or(key, "")
    return key_words(raw) if raw else ""


def shown_or(value: object, fallback: str) -> str:
    """`value` on one line, or `fallback` when it is missing or an empty placeholder."""
    line = " ".join(str(value).split()) if value is not None else ""
    return fallback if line.lower() in _EMPTY_WORDS else line


__all__ = ["ist_day", "ist_moment", "key_words", "label_or_key", "month_words", "shown_or"]
