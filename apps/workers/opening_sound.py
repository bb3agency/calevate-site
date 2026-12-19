"""An agent's opening, made as sound before anybody rings (`apps/api/engine/opening_sound.py`).

Promised through the outbox when an agent of our own loop is saved, and asked for again by a call
that found none. A failure costs nobody anything but the moment it would have saved: the opening is
spoken live until the next save or call asks again.
"""

from __future__ import annotations

from typing import Any, Final

from arq import Retry
from whyb_shared.backoff import ladder_delay_s

from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.engine.opening_sound import make
from apps.api.engine.vendor_http import EngineRejectedError

log = get_logger(__name__)

_RETRY_AFTER_S: Final = (30, 120, 600)


async def make_opening_sound(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    ref = str(payload["ref"])
    try:
        return await make(ref)
    except EngineRejectedError as exc:
        # The agent has gone, or the voice refuses these words: asking again changes neither.
        log.warning("opening_sound_refused", extra={"engine_agent_ref": ref, "reason": exc.code})
        return "refused"
    except ProblemError as exc:
        attempt = job_try(ctx)
        if attempt < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(_RETRY_AFTER_S, attempt)) from exc
        log.warning("opening_sound_not_made", extra={"engine_agent_ref": ref, "reason": exc.code})
        return "failed"


__all__ = ["make_opening_sound"]
