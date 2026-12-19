"""The call loop's secret, kept in its Pipecat Cloud secret set.

On Pipecat Cloud the loop reads `WORKER_API_TOKEN` from a secret set
(`apps/voice-worker/pcc-deploy.toml`), so a new `voice_worker_api_token` saved in the console is
not in use there until the set holds it and the agent is redeployed; until then every call the
loop opens is refused. Enqueued through the outbox by `ops/secret_routes` in the transaction
that stored the token, and by the ops console's Sync button. Does nothing while the console
says the loop runs on our own server. The value is read from the store and never logged.
"""

from __future__ import annotations

from typing import Any, Final

from arq import Retry
from whyb_shared.backoff import ladder_delay_s

from apps.api.core.alerting import alert, resolve_alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.engine.pipecat_cloud import (
    LoopNotRestartedError,
    PipecatCloud,
    push_loop_secrets,
    runs_on_pipecat_cloud,
)
from apps.api.ops.secret_service import resolve_secrets

log = get_logger(__name__)

_RETRY_AFTER_S: Final = (30, 120, 600)
#: The set was not written: whatever it held, the loop still reads.
_NOT_WRITTEN: Final = "pipecat_cloud_secret_not_synced"
#: The set was written and the running loop was not restarted, so it holds the old one.
_NOT_RESTARTED: Final = "pipecat_cloud_loop_not_restarted"


async def _token() -> str:
    async with untenanted_session() as session:
        stored = (await resolve_secrets(session)).values
    return str(stored.get("voice_worker_api_token") or get_settings().voice_worker_api_token or "")


async def push_pipecat_cloud_secrets(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Retried with backoff; alarmed when it gives up, saying which half was not done. With no
    agent made yet the secret is in place for it and nothing is wrong."""
    del payload
    cfg = get_settings()
    if not runs_on_pipecat_cloud(cfg):
        return "own_server"
    token = (await _token()).strip()
    if not token:
        return "no_token"
    attempt = job_try(ctx)
    try:
        agent = await push_loop_secrets(PipecatCloud(cfg), cfg, token=token)
    except ProblemError as exc:
        permanent = exc.kind in ("validation", "business_rule")
        if not permanent and attempt < WORKER_MAX_TRIES:
            raise Retry(defer=ladder_delay_s(_RETRY_AFTER_S, attempt)) from exc
        if isinstance(exc, LoopNotRestartedError):
            resolve_alert("CORE_LOGIC", _NOT_WRITTEN)
            alert(
                "CORE_LOGIC",
                "pipecat_cloud_loop_not_restarted",
                detail=(
                    "The call loop's new secret is saved on Pipecat Cloud, but the loop was not "
                    "restarted to read it, so calls it opens are refused until it is. Redeploy "
                    "the agent in Pipecat Cloud, or press Sync secret again."
                ),
                reason=str(getattr(exc.__cause__, "code", "")),
            )
            return "not_restarted"
        alert(
            "CORE_LOGIC",
            "pipecat_cloud_secret_not_synced",
            detail=(
                f"The call loop's secret did not reach its Pipecat Cloud secret set ({exc.code}). "
                "If the loop is running on another secret, every call it opens is "
                "refused. Open the ops console's Pipecat Cloud panel and press Sync secret."
            ),
            reason=exc.code,
        )
        return "failed"
    resolve_alert("CORE_LOGIC", _NOT_WRITTEN)
    resolve_alert("CORE_LOGIC", _NOT_RESTARTED)
    if agent is None:
        log.info("pipecat_cloud_secrets_pushed", extra={"agent": None})
        return "synced_no_agent"
    log.info("pipecat_cloud_secrets_pushed", extra={"agent": agent.name})
    return "synced"


__all__ = ["push_pipecat_cloud_secrets"]
