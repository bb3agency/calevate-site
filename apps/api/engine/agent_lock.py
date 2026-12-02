"""One writer at a time for a vendor agent that is only ever written whole (D-1097).

Bolna has no route for one tool: a tool changes by reading the agent, changing its document
and putting the whole document back, and a publish does the same from the other side. Two of
those at once and the later write undoes the earlier one, so a client's tool can vanish with
nothing reporting it. Publishes, the in-call tool sync and the drift sweep run in different
processes, so the lock is in Redis.

A lease, not a mutex held for ever: a worker killed mid-write frees the agent by itself.
Redis being down falls back to this process's own lock rather than stopping every publish;
the drift sweep repairs what two processes then interleaved.
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final
from weakref import WeakValueDictionary

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.redis import get_redis, release_lease

log = get_logger(__name__)

#: Longer than the writes it covers: five vendor requests of at most ten seconds each.
LEASE_S: Final = 60
#: How long a second writer waits for the first before saying so.
WAIT_S: Final = 45.0
_POLL_S: Final = 0.2

_local: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def _busy() -> ProblemError:
    return ProblemError(
        kind="transient",
        code="engine_agent_busy",
        title="This agent is being updated",
        detail="Another change to this agent is still being saved.",
        remediation="Try again in a minute.",
    )


async def _take(key: str, token: str) -> bool:
    """True once the lease is ours; False when Redis cannot say, so nothing is held."""
    deadline = asyncio.get_running_loop().time() + WAIT_S
    while True:
        try:
            if await get_redis().set(key, token, nx=True, ex=LEASE_S):
                return True
        except Exception as exc:
            log.warning("engine_agent_lock_unavailable", extra={"error": type(exc).__name__})
            return False
        if asyncio.get_running_loop().time() >= deadline:
            raise _busy()
        await asyncio.sleep(_POLL_S)


@asynccontextmanager
async def writing_agent(engine: str, name: str) -> AsyncIterator[None]:
    """Hold `engine`'s agent `name` (its id, or the tag it is found by) for one write."""
    digest = hashlib.sha256(f"{engine}\x00{name}".encode()).hexdigest()
    key = f"engine:agent-write:{digest}"
    local = _local.get(key)
    if local is None:
        local = _local[key] = asyncio.Lock()
    async with local:
        token = secrets.token_hex(16)
        held = await _take(key, token)
        try:
            yield
        finally:
            if held:
                try:
                    await release_lease(get_redis(), key, token)
                except Exception as exc:
                    log.warning(
                        "engine_agent_lock_not_released", extra={"error": type(exc).__name__}
                    )


__all__ = ["LEASE_S", "WAIT_S", "writing_agent"]
