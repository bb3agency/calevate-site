"""What one engine gives the conformance suite so that it can be held to every clause."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import httpx
from calevate_shared.engine import VoiceEngine


@dataclass(frozen=True, slots=True)
class Subject:
    engine_id: str
    #: A fresh adapter over a fresh double of its vendor. True asks for a double holding more
    #: calls than the adapter will read, so a listing that stopped short has to say so.
    make: Callable[[bool], VoiceEngine]
    #: The adapter over a transport of the clause's choosing: the failure paths. None for an
    #: engine that reaches no vendor over HTTP.
    over: Callable[[Callable[[httpx.Request], httpx.Response]], VoiceEngine] | None = None


__all__ = ["Subject"]
