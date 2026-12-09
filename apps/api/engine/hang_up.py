"""Ending a call on the line, whatever its state, in our terms.

`VoiceEngine.end_call` deliberately leaves a CONNECTED call alone: its callers (the big red
switch, a do-not-call recall) pull back dials nobody answered, and must never hang up on a
person mid-sentence. A test call is the other case: the person on the line is the owner who
placed it, and "End call" is them asking for exactly that.

Whether a call can be ended is the engine's that made it (`engine_for`), and on Bolna also the
line's: only a call on our own carrier account can be ended once it rings.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class HangsUpCalls(Protocol):
    """An engine that can end a call it is holding, ringing or connected."""

    async def hang_up_call(self, handle: str) -> None: ...


@runtime_checkable
class EndsSomeCalls(Protocol):
    """An engine that can end a connected call only on some lines: Bolna, on a number of our own
    carrier account (`engine/bolna_line.py`). Its `hang_up_call` refuses the others."""

    def ends_calls_from(self, *, own_line: str | None) -> bool: ...


def can_end(engine: object, *, live: bool, own_line: str | None) -> bool:
    """Whether the End call control is offered for a call on `engine` that is still `live`.
    `own_line` is the carrier recorded for the number of our own carrier account it rang from or
    to, None when it rang on none."""
    if not live or not isinstance(engine, HangsUpCalls):
        return False
    return not isinstance(engine, EndsSomeCalls) or engine.ends_calls_from(own_line=own_line)


__all__ = ["EndsSomeCalls", "HangsUpCalls", "can_end"]
