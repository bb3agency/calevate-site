"""The agent that answers WHYB Voice's test numbers on Bolna, kept as the console says (D-1097).

* `converge_bolna_trial_line`: a save of the switch or of a test number. Enqueued through the
  outbox by `ops/config_service` in the transaction that stored it.
* `check_bolna_trial_line`: hourly. Puts back a mapping or an agent changed in Bolna's console,
  and rewrites the agent from the composer this release ships.

Both do nothing on a deployment with no Bolna key (`campaigns/platform_line_answer.py`).
"""

from __future__ import annotations

from typing import Any, Final

from arq import Retry
from whyb_shared.backoff import ladder_delay_s

from apps.api.campaigns.platform_line_answer import LineAnswer, converge_platform_line_answer
from apps.api.core.alerting import alert, resolve_alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try

log = get_logger(__name__)

_RETRY_AFTER_S: Final = (30, 120, 600)
_EPISODE: Final = "bolna:trial-line"


def _summary(done: LineAnswer) -> str:
    resolve_alert("CORE_LOGIC", "bolna_trial_line_failed", episode=_EPISODE)
    return f"{done.state} answered={done.answered} released={done.released}"


def _alarm(code: str) -> None:
    alert(
        "CORE_LOGIC",
        "bolna_trial_line_failed",
        detail=(
            f"WHYB Voice's test numbers on Bolna could not be set as the console says ({code}). "
            "With Answer callers who ring our test numbers back on, a caller ringing one back "
            "may hear nothing; with it off, our agent may still be answering them at our cost. "
            "Check the numbers and the agent named WHYB Voice test number in Bolna's console. "
            "The hourly check tries again."
        ),
        episode=_EPISODE,
        reason=code,
    )


async def converge_bolna_trial_line(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Put the test numbers right after a save. Retried with backoff; alarmed when it gives up."""
    del payload
    attempt = job_try(ctx)
    try:
        return _summary(await converge_platform_line_answer())
    except ProblemError as exc:
        permanent = exc.kind in ("validation", "business_rule")
        if not permanent and attempt < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(_RETRY_AFTER_S, attempt)) from exc
        _alarm(exc.code)
        return "failed"


async def check_bolna_trial_line(ctx: dict[str, Any]) -> str:
    """Hourly: the test numbers on Bolna are answered, or not, as the console says."""
    del ctx
    try:
        return _summary(await converge_platform_line_answer())
    except ProblemError as exc:
        _alarm(exc.code)
        return "failed"


__all__ = ["check_bolna_trial_line", "converge_bolna_trial_line"]
