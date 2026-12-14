"""Founder-owned word lists Pip's code matches against, read from data files.

Indian-language words are never written in code (founder rule): they live in JSON files
beside `calevate_shared/spoken_style.json`, where the founder adds or removes them, and are
read the same way (`importlib.resources`, once per process). Each file carries an `_about`
saying what its words are for.

- `provider_spellings.json` — AI provider names spelled in Indian scripts; Pip's answers
  must not contain them (`identity.names_a_vendor`).
- `planning_markers.json` — words that send a question to the planning model
  (`model_tiers.route_tier`).
- `reported_question_words.json` — words that show somebody else is asking what the assistant
  is (`identity.identity_answer`).
"""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from typing import Any


def _load(name: str) -> Any:
    return json.loads(resources.files("calevate_shared").joinpath(name).read_text(encoding="utf-8"))


def _strings(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
        raise ValueError(f"{where} must be a list of non-empty strings")
    return tuple(value)


@cache
def provider_spellings() -> tuple[str, ...]:
    """The provider-name spellings in Indian scripts, casefolded as `identity` compares."""
    listed = _load("provider_spellings.json").get("spellings")
    return tuple(word.casefold() for word in _strings(listed, "provider_spellings.json"))


@cache
def planning_markers() -> tuple[str, ...]:
    """The words that make a question a multi-step or scheduled one, as listed."""
    listed = _load("planning_markers.json").get("markers")
    return _strings(listed, "planning_markers.json")


@cache
def reported_question_words() -> tuple[str, ...]:
    """The words before an identity question that make it somebody else's, as listed."""
    listed = _load("reported_question_words.json").get("words")
    return _strings(listed, "reported_question_words.json")


__all__ = ["planning_markers", "provider_spellings", "reported_question_words"]
