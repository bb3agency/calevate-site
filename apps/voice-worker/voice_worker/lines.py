"""The few sentences the loop says on its own account, read from `lines.json` beside it."""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from typing import Any, Literal

LineKey = Literal["say_again", "trouble", "time_up", "cannot_share"]


@cache
def _raw() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(
        resources.files(__package__).joinpath("lines.json").read_text(encoding="utf-8")
    )
    return raw


def line_for(key: LineKey, language: str) -> str:
    """The line in the call's language; English where nobody has written it."""
    by_language: dict[str, str] = _raw()["lines"][key]["by_language"]
    if language in by_language:
        return by_language[language]
    base = language.split("-")[0].lower()
    for tag, text in by_language.items():
        if tag.split("-")[0].lower() == base:
            return text
    return by_language["en-IN"]


def stand_in_voice() -> tuple[str, str]:
    """(model, speaker) that can say a last line when the agent's own voice cannot."""
    voice = _raw()["stand_in_voice"]
    return str(voice["model"]), str(voice["speaker"])


__all__ = ["LineKey", "line_for", "stand_in_voice"]
