"""The last check on a client-realm answer: no machinery reaches a business owner (D-1092).

Read tools hand the model ids so it can chain one lookup into the next (`[lead_id …]`,
`[call_id …]`, `[campaign_id …]`, `[hold_id …]`, `[question_key …]`), and the prompt tells it
never to repeat them (`prompt.PLAIN_WORDS_RULE`). A prompt rule is followed most of the time:
on 2 Dec 2026 an owner was shown "[lead_id 01a1a686-…]" twice in one answer. This filter is
the deterministic half, as `identity.IdentityEgress` is for vendor names, and it runs after
that one on the client realm only — the admin console's Pip may show ids to an operator.

What it rewrites, and nothing else:
- a bracketed id marker, or an id key followed by its value (`lead_id 0190…`, `id 0190…`),
  is removed, and a bracket or parenthesis left holding only markers goes with it;
- a bare uuid is removed;
- the masked-phone marker `[phone ••43]` reads "(number ending 43)";
- a snake_case code word (`call_back_booked`, `no_answer`) reads as words.

WHY REMOVE AND NOT LINK. The answer renderer turns no text into a link by design
(`apps/web/src/components/copilot/answerText.tsx`: a model must not put a destination in
front of a client), and the rows a step can open are already offered as links beside the
answer (`step_results`). So an id in prose has no reader and is dropped.

STREAMING. Answers arrive in fragments, so the last `_HOLD` characters are kept back, raw,
until more text or the end arrives, and a cut never falls inside a match: every pattern is
shorter than the hold, so a marker split across fragments is still seen whole.
"""

from __future__ import annotations

import re
from typing import Final

#: An id key the read tools print: `lead_id`, `call_id`, `hold_id`, `question_key`, `id`.
_ID_KEY: Final = r"(?:[a-z]+_)*(?:id|key)"
_UUID: Final = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
#: The sentinel a removed marker leaves until its surroundings are tidied. A control
#: character no model emits and no renderer shows.
_GONE: Final = "\x00"

_BRACKET_MARKER: Final = re.compile(rf"\[\s*{_ID_KEY}\s*[:=]?\s+[^\]\n]{{1,160}}\]")
_KEYED_UUID: Final = re.compile(rf"\b{_ID_KEY}\b\s*[:=]?\s*`?{_UUID}`?")
_BARE_UUID: Final = re.compile(rf"`?\b{_UUID}\b`?")
#: A kind word and its uuid in brackets: "(inbound_line 0190…)", "[campaign 0190…]".
_KIND_UUID: Final = re.compile(rf"(?<=[(\[])[a-z]+(?:_[a-z]+)*\s+{_UUID}")
_PHONE_MARKER: Final = re.compile(r"\[phone\s+[•*.]+\s*(\d{2,4})\]")
#: A parenthesis or bracket holding only removed markers and the words that joined them.
_EMPTY_GROUP: Final = re.compile(
    rf"\s*[(\[]\s*{_GONE}(?:\s*(?:,|;|/|&|and|or)?\s*{_GONE})*\s*[)\]]"
)
_SENTINEL_RUN: Final = re.compile(rf"\s*{_GONE}(?:\s*(?:,|;|/|&|and|or)?\s*{_GONE})*")
#: A snake_case word not inside an address, a path or a file name.
_SNAKE: Final = re.compile(r"(?<![\w@./:\\-])`?([a-z]+(?:_[a-z]+)+)`?(?![\w@/\\-]|\.\w)")

_ANY_ID: Final = (
    rf"(?:{_BRACKET_MARKER.pattern}|{_KEYED_UUID.pattern}|{_KIND_UUID.pattern}"
    rf"|{_BARE_UUID.pattern})"
)
#: A parenthesis of ids before rewriting, so a cut never splits one from its brackets.
_RAW_GROUP: Final = re.compile(rf"[(\[]\s*{_ANY_ID}(?:\s*(?:,|;|/|&|and|or)?\s*{_ANY_ID})*\s*[)\]]")
#: Punctuation a removed id left dangling before the end of its sentence.
_DANGLING: Final = re.compile(r"\s*[,;:](?=\s*[.!?)\n])")
#: What a cut must not fall inside: each pattern with the space and punctuation before it,
#: and any word (a cut inside `my_file.py` would show `my file` and then `.py`).
_UNCUTTABLE: Final = (
    re.compile(rf"[,;:]?\s*{_RAW_GROUP.pattern}"),
    re.compile(rf"[,;:]?\s*{_ANY_ID}"),
    re.compile(rf"\s*{_PHONE_MARKER.pattern}"),
    re.compile(r"\S+"),
)


def _safe_cut(held: str, cut: int) -> int:
    """The latest point at or before `cut` that no `_UNCUTTABLE` match straddles."""
    moved = True
    while moved and cut > 0:
        moved = False
        for pattern in _UNCUTTABLE:
            for match in pattern.finditer(held, 0, min(len(held), cut + _HOLD)):
                if match.start() < cut < match.end():
                    cut, moved = match.start(), True
    return cut


#: How much of the tail is held back, raw. One bracketed marker is at most about 180
#: characters and a uuid one about 50, so 320 holds a parenthesis of five uuid markers
#: whole; the cost is that much latency at the end of a fragment, released at `close`.
_HOLD: Final = 320


def rewrite(text: str) -> tuple[str, int]:
    """`text` with every pattern above rewritten, and how many rewrites there were."""
    count = 0

    def gone(_: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return _GONE

    out = _PHONE_MARKER.sub(lambda m: f"(number ending {m.group(1)})", text)
    count += len(_PHONE_MARKER.findall(text))
    out = _BRACKET_MARKER.sub(gone, out)
    out = _KEYED_UUID.sub(gone, out)
    out = _KIND_UUID.sub(gone, out)
    out = _BARE_UUID.sub(gone, out)
    out = _EMPTY_GROUP.sub("", out)
    out = _SENTINEL_RUN.sub("", out)
    if count:
        out = _DANGLING.sub("", out)

    def words(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return match.group(1).replace("_", " ")

    out = _SNAKE.sub(words, out)
    return out, count


class OwnerEgress:
    """A streaming filter over one client-realm answer; `rewrites` counts what it changed."""

    __slots__ = ("_pending", "rewrites")

    def __init__(self) -> None:
        self._pending = ""
        self.rewrites = 0

    def feed(self, text: str) -> str:
        """Take one fragment; give back what may go out now."""
        held = self._pending + text
        cut = _safe_cut(held, max(0, len(held) - _HOLD))
        self._pending = held[cut:]
        out, count = rewrite(held[:cut])
        self.rewrites += count
        return out

    def close(self) -> str:
        """End of the answer: what is still held, rewritten."""
        out, count = rewrite(self._pending)
        self.rewrites += count
        self._pending = ""
        return out


__all__ = ["OwnerEgress", "rewrite"]
