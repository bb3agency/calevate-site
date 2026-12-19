"""A Gnani voice timed beside the Sarvam one that stands in for it, from where the loop runs.

Part of the delay measure (`measure.py`) when the voice measured is Gnani's. It uses the loop's own
sockets (`voice_links.py`) outside any call, so each figure is the provider and the network alone:

* connect: a new socket, from nothing to ready for text.
* first sound: from a sentence being asked for to the first of it that can be heard.
* gap: the quiet a caller would hear before the next sentence of one reply, after the sound of the
  one before has been played. 0 when the next was ready in time.
* reopen: from a caller cutting in to a new socket being ready, the old request dropped.

Their documents promise none of these, so this is the only way to know them.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from contextlib import aclosing
from typing import Any, Final, Protocol

from voice_worker.latency import figures
from voice_worker.providers import _without_lead_in
from voice_worker.settings import BYTES_PER_SECOND
from voice_worker.voice_links import VoiceLink, VoiceLostError


class CallerLine(Protocol):
    """`measure.CallerLine`."""

    @property
    def text(self) -> str: ...

    @property
    def language(self) -> str: ...


TRIES: Final = 5
#: The smaller Gnani plans allow one request a second, and whether a socket counts as one is not
#: documented.
_BETWEEN_SOCKETS_S: Final = 1.1
_PATIENCE_S: Final = 10.0

MEASURES: Final[dict[str, str]] = {
    "connect": "opening a socket",
    "first_sound": "sentence -> first sound",
    "gap": "quiet heard before the next sentence",
    "reopen": "caller cuts in -> new socket ready",
}


def characters(lines: Sequence[CallerLine]) -> int:
    """What each provider is sent: every line `TRIES` times, and the first again per cut-in."""
    return TRIES * (sum(len(line.text) for line in lines) + len(lines[0].text))


async def _sent() -> None:
    """A call charges its text here; this run has counted its own (`characters`)."""


async def _spoken(link: VoiceLink, line: CallerLine, *, cut: bool = False) -> tuple[float, float]:
    """(seconds to the first sound, seconds of sound). `cut`: leave at the first sound."""
    clock = asyncio.get_running_loop()
    asked, first, size = clock.time(), 0.0, 0
    until = asked + _PATIENCE_S
    async with aclosing(link.say(line.text, line.language, by=lambda: until, sent=_sent)) as sounds:
        async for sound in sounds:
            if not first and _without_lead_in(sound):
                first = clock.time() - asked
            size += len(sound)
            if cut and first:
                break
    if not first:
        raise VoiceLostError("error")
    return first, size / BYTES_PER_SECOND


async def _time_one(make: Callable[[], VoiceLink], lines: Sequence[CallerLine]) -> dict[str, Any]:
    clock = asyncio.get_running_loop()
    took: dict[str, list[int]] = defaultdict(list)
    failures: list[str] = []

    def note(measure: str, seconds: float) -> None:
        took[measure].append(round(seconds * 1000))

    for _ in range(TRIES):
        link, began = make(), clock.time()
        try:
            await link.ready(began + _PATIENCE_S)
            note("connect", clock.time() - began)
        except VoiceLostError as lost:
            failures.append(f"connect: {lost.why}")
        finally:
            link.close()
        await asyncio.sleep(_BETWEEN_SOCKETS_S)
    link = make()
    try:
        for _ in range(TRIES):
            heard_until = 0.0
            for line in lines:
                asked = clock.time()
                try:
                    first, seconds = await _spoken(link, line)
                except VoiceLostError as lost:
                    failures.append(f"speech: {lost.why}")
                    await asyncio.sleep(_BETWEEN_SOCKETS_S)
                    continue
                note("first_sound", first)
                sounded = asked + first
                if heard_until:
                    note("gap", max(0.0, sounded - heard_until))
                heard_until = max(heard_until, sounded) + seconds
            await asyncio.sleep(_BETWEEN_SOCKETS_S)
            try:
                await _spoken(link, lines[0], cut=True)
                cut = clock.time()
                await link.ready(cut + _PATIENCE_S)
                note("reopen", clock.time() - cut)
            except VoiceLostError as lost:
                failures.append(f"reopen: {lost.why}")
            await asyncio.sleep(_BETWEEN_SOCKETS_S)
    finally:
        link.close()
    return {
        **{
            measure: None
            if (got := figures(took[measure])) is None
            else {"n": got.n, "median_ms": round(got.median_ms), "worst_ms": got.max_ms}
            for measure in MEASURES
        },
        "failures": failures,
    }


async def time_voices(
    links: Mapping[str, Callable[[], VoiceLink]], lines: Sequence[CallerLine]
) -> dict[str, Any]:
    """Each of `links` timed, one provider after the other so neither slows the other down."""
    return {name: await _time_one(make, lines) for name, make in links.items()}


def voices_table(found: Mapping[str, Any]) -> str:
    """Milliseconds, median and worst, one row a measure and one column a voice."""
    width = max(map(len, MEASURES.values()))
    rows = [f"{'voice alone, median / worst ms':<{width}}  " + "".join(f"{n:>18}" for n in found)]
    for measure, label in MEASURES.items():
        cells = [
            "not reached"
            if (got := each[measure]) is None
            else f"{got['median_ms']} / {got['worst_ms']}"
            for each in found.values()
        ]
        rows.append(f"{label:<{width}}  " + "".join(f"{cell:>18}" for cell in cells))
    for name, each in found.items():
        if each["failures"]:
            rows.append(f"{name}: {len(each['failures'])} failed ({', '.join(each['failures'])})")
    return "\n".join(rows)


__all__ = ["MEASURES", "TRIES", "characters", "time_voices", "voices_table"]
