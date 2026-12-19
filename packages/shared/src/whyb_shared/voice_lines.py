"""The few sentences our own call loop says on its own account (D-1097, D-1119).

`voice_lines.json` beside this module is the shipped default. The founder writes over a line,
one language at a time, on Ops > How agents speak; each API process installs what he
wrote (`spoken_lines.install`), and the API sends a call the lines of its language when it opens
(`VoiceSession.own_lines`), so a change is said on the next call without a deploy. The loop holds
the same file for a line it was not sent.

A language nobody wrote a line for hears the English one: a caller told something in English is
better served than one who hears nothing, and no line is ever made up here.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any, Final, Literal, get_args

from whyb_shared import spoken_lines
from whyb_shared.languages import find_language
from whyb_shared.spoken_lines import AgentLineKey, in_own_script

LineKey = Literal["say_again", "trouble", "time_up", "cannot_share"]
LINE_KEYS: Final[tuple[LineKey, ...]] = get_args(LineKey)

#: Where a line comes from: the founder wrote it, the file has it, the file has a machine's draft
#: of it, or nobody wrote it in this language and the English one is said.
#: "platform" is a line nobody wrote where the voice platform asks in its own words.
LineSource = Literal["written", "shipped", "draft", "missing", "platform"]

ENGLISH: Final = "en-IN"
#: A line is said to a caller who is waiting, so it is a sentence or two.
MAX_LINE_CHARS: Final = 200
_ENGLISH_LETTER: Final = re.compile(r"[A-Za-z]")
#: Read aloud as words, or not at all.
_NOT_SPOKEN: Final = frozenset("*_#`{}[]<>|")


@dataclass(frozen=True, slots=True)
class SaidLine:
    text: str
    #: The language it is written in, which is English when `source` is "missing".
    language: str
    source: LineSource


@cache
def _raw() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(
        resources.files(__package__).joinpath("voice_lines.json").read_text(encoding="utf-8")
    )
    return raw


def use(key: LineKey) -> str:
    """When the line is said, in plain words."""
    return str(_raw()["lines"][key]["use"])


def shipped(key: LineKey) -> Mapping[str, str]:
    by_language: dict[str, str] = _raw()["lines"][key]["by_language"]
    return by_language


def _in_language(key: LineKey, tag: str, written: Mapping[tuple[str, str], str]) -> SaidLine | None:
    own = written.get((key, tag))
    if own:
        return SaidLine(own, tag, "written")
    text = shipped(key).get(tag)
    if text is None:
        return None
    return SaidLine(text, tag, "draft" if tag in _raw()["drafted"] else "shipped")


def _base(tag: str) -> str:
    return tag.split("-")[0].lower()


def said(
    key: LineKey, language: str, *, written: Mapping[tuple[str, str], str] | None = None
) -> SaidLine:
    """What a call in `language` says: its own line, one in the same language under another tag,
    or the English one. `written` reads those lines instead of the installed ones, for a screen
    that shows what was saved before this process has installed it."""
    lines = spoken_lines.written() if written is None else written
    if (found := _in_language(key, language, lines)) is not None:
        return found
    for tag in dict.fromkeys((*(t for k, t in lines if k == key), *shipped(key))):
        if _base(tag) == _base(language) and (found := _in_language(key, tag, lines)) is not None:
            return found
    english = _in_language(key, ENGLISH, lines)
    assert english is not None, f"voice_lines.json has no English line {key!r}"
    return SaidLine(english.text, ENGLISH, "missing")


def agent_line(
    key: AgentLineKey,
    language: str,
    *,
    written: Mapping[tuple[str, str], str],
    platform_asks: bool,
) -> SaidLine:
    """What an agent in `language` says for `key` (`spoken_lines`). `platform_asks`: the voice
    platform has its own "are you still there?" in the caller's language, so a quiet caller is
    asked that where nobody wrote a line."""
    if written.get((key, language)):
        return SaidLine(written[key, language], language, "written")
    text = spoken_lines.lines(key, over={}).get(language)
    if text is not None and in_own_script(text, language):
        ours = language == ENGLISH or language in spoken_lines.founder_wrote(key)
        return SaidLine(text, language, "shipped" if ours else "draft")
    if key == "handover":
        english = spoken_lines.lines(key, over=written)[ENGLISH]
        return SaidLine(english, ENGLISH, "missing")
    if platform_asks:
        return SaidLine("", language, "platform")
    english = spoken_lines.lines("still_on_call", over=written)[ENGLISH]
    return SaidLine(english, ENGLISH, "shipped" if language == ENGLISH else "missing")


def lines_for(language: str) -> dict[str, str]:
    """Every line in one language, by name."""
    return {key: said(key, language).text for key in LINE_KEYS}


def stand_in_voice(gender: str | None = None) -> tuple[str, str]:
    """(model, speaker) that can speak when the agent's own voice, of `gender`, cannot."""
    voice = _raw()["stand_in_voice"]
    return str(voice["model"]), str(voice["male_speaker" if gender == "male" else "speaker"])


def problem(language: str, text: str) -> str | None:
    """Why `text` cannot be said as it is written, in plain words; None when it can."""
    if not text.strip():
        return "Write the line, or use the shipped one."
    if len(text) > MAX_LINE_CHARS:
        return f"Keep the line under {MAX_LINE_CHARS} letters: the caller is waiting."
    if _NOT_SPOKEN & set(text) or "\n" in text:
        return "Write one plain line, without brackets, stars or other marks."
    row = find_language(language)
    latin = row is None or row.script.iso15924 == "Latn"
    if not latin and (_ENGLISH_LETTER.search(text) or not in_own_script(text, language)):
        name = row.english_name if row is not None else language
        return f"Write every word in {name} letters. The voice reads English letters as English."
    return None


__all__ = [
    "ENGLISH",
    "LINE_KEYS",
    "MAX_LINE_CHARS",
    "LineKey",
    "LineSource",
    "SaidLine",
    "agent_line",
    "lines_for",
    "problem",
    "said",
    "shipped",
    "stand_in_voice",
    "use",
]
