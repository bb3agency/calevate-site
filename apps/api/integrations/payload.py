"""How a destination names one value of an event's `data` (docs/WEBHOOKS.md §1.2).

A call event carries the details the agent captured under `fields`, keyed by that agent's
own extraction schema, so what a business captures (a budget, a crop, a party size) reaches
its CRM without a payload key written for any one kind of business. A Sheets column or a
LeadSquared attribute names a top-level key (`outcome`) or a captured detail as
`fields.<key>` (`fields.party_size`).
"""

from __future__ import annotations

from typing import Any, Final

#: The `data` key holding the call's captured details.
FIELDS_KEY: Final = "fields"
_PREFIX: Final = f"{FIELDS_KEY}."


def event_value(data: dict[str, Any], name: str) -> Any:
    """The value `name` points at, or None when the event does not carry it."""
    if name.startswith(_PREFIX):
        captured = data.get(FIELDS_KEY)
        return captured.get(name[len(_PREFIX) :]) if isinstance(captured, dict) else None
    return data.get(name)


__all__ = ["FIELDS_KEY", "event_value"]
