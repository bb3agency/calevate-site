"""Why a campaign put a person back to wait without ringing them, in the business's words.

The sentences live in `waiting_words.json` beside this module, so the wording changes without
a code change. A gate refusal carries its own sentence (`DispatchDecision.reason`), written for
the business already; it is used first, and the data file names the dispatcher's own rules.
"""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from typing import Any


@cache
def _words() -> dict[str, Any]:
    raw = resources.files(__package__).joinpath("waiting_words.json").read_text(encoding="utf-8")
    loaded: dict[str, Any] = json.loads(raw)
    return loaded


def waiting_reason(rule: str, given: str | None = None) -> str:
    """The sentence the people list shows for a person waiting under `rule`."""
    if given:
        return given
    words = _words()
    return str(words["rules"].get(rule) or words["default"])


__all__ = ["waiting_reason"]
