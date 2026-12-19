"""The knock that starts a copy of our call loop on Pipecat Cloud before somebody is on the line.

With no copy kept ready there, a call waits in silence while one starts. A session that has ended
leaves its copy waiting five minutes for the next one, and nothing is charged for that wait
(`own-loop-findings/2026-12-11/pipecat-docs/pipecat-cloud/guides/capacity-planning.md`, "Agent
Cooldown"), so a session that carries no call is how a call is got ready for.

The knock is a WebSocket session whose `body` is `knock_body`. The loop says it is awake, and to
whoever proves that they hold its secret also what our API makes of it. The proof is why a stranger
who finds the address cannot hold a copy open on our bill. A loop older than this takes the knock
for something that is no call and closes it, which wakes it all the same.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from collections.abc import Mapping
from typing import Any, Final

KNOCK: Final = "warm"
#: What the loop sends: that it is awake, then what our API said to it.
AWAKE: Final = "awake"
API_SAID: Final = "api"
#: The longest a session waits for a copy ("If no instance is ready within about 2 minutes, the
#: session is dropped", `pipecat-cloud/fundamentals/scaling.md`).
START_LIMIT_S: Final = 120
#: How long a proof is good for: the longest start, and clocks that differ a little.
_PROOF_FRESH_S: Final = 300


def _proof(token: str, at: int) -> str:
    return hmac.new(token.encode(), f"{KNOCK}:{at}".encode(), hashlib.sha256).hexdigest()


def knock_body(token: str) -> dict[str, Any]:
    at = int(time.time())
    return {KNOCK: {"at": at, "proof": _proof(token, at)}}


def is_knock(body: Any) -> bool:
    return isinstance(body, Mapping) and KNOCK in body


def is_ours(body: Any, token: str) -> bool:
    """Whether whoever knocked holds the loop's secret."""
    said = body.get(KNOCK) if isinstance(body, Mapping) else None
    if not isinstance(said, Mapping):
        return False
    at, proof = said.get("at"), said.get("proof")
    if not isinstance(at, int) or not isinstance(proof, str):
        return False
    return abs(time.time() - at) <= _PROOF_FRESH_S and hmac.compare_digest(
        _proof(token, at).encode(), proof.encode()
    )


__all__ = ["API_SAID", "AWAKE", "KNOCK", "START_LIMIT_S", "is_knock", "is_ours", "knock_body"]
