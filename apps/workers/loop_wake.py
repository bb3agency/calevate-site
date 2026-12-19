"""Start a copy of our call loop for an owner about to test their agent (`engine/loop_wake`).

Enqueued when a full number is typed into a test-call form, so that the wait is spent on typing and
not on the line. Nothing is kept running for it: unused, the copy ends by itself in five minutes.
"""

from __future__ import annotations

from typing import Any

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.engine.loop_wake import wake_for_somebody

log = get_logger(__name__)


async def wake_call_loop(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Never retried: by then the call has been made, and its own dial wakes the loop."""
    del ctx, payload
    cfg = get_settings()
    if cfg.voice_worker_runs_on != "pipecat_cloud":
        return "own_server"
    try:
        return await wake_for_somebody(cfg)
    except ProblemError as exc:
        log.warning("call_loop_not_woken", extra={"code": exc.code})
        return "not_set_up"


__all__ = ["wake_call_loop"]
