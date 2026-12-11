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
from calevate_shared.backoff import ladder_delay_s

from apps.api.core.alerting import alert, resolve_alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.core.settings import get_settings
from apps.api.db.session import untenanted_session
from apps.api.engine.pipecat_cloud import PipecatCloud, push_loop_secrets, runs_on_pipecat_cloud
from apps.api.ops.secret_service import resolve_secrets

log = get_logger(__name__)

_RETRY_AFTER_S: Final = (30, 120, 600)
_ALARM: Final = "pipecat_cloud_secret_not_synced"


async def _token() -> str:
    async with untenanted_session() as session:
        stored = (await resolve_secrets(session)).values
    return str(stored.get("voice_worker_api_token") or get_settings().voice_worker_api_token or "")


async def push_pipecat_cloud_secrets(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Retried with backoff; alarmed when it gives up."""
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
        alert(
            "CORE_LOGIC",
            _ALARM,
            detail=(
                f"The call loop's secret did not reach its Pipecat Cloud secret set ({exc.code}). "
                "Until it does, every call the loop opens is refused. Open the ops console's "
                "Pipecat Cloud panel and press Sync secret."
            ),
            reason=exc.code,
        )
        return "failed"
    resolve_alert("CORE_LOGIC", _ALARM)
    log.info("pipecat_cloud_secrets_pushed", extra={"agent": agent.name})
    return "synced"


__all__ = ["push_pipecat_cloud_secrets"]
