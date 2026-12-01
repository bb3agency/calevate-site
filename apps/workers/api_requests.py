"""The API activity log's two jobs (W2.8, D-1047): move the request stream into
`api_requests` every minute, and delete what is past its 30 days once a day."""

from __future__ import annotations

from typing import Any, Final

from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.public_api import activity
from apps.workers.fleet_walk import WalkBudget, resumed_walk

log = get_logger(__name__)

FLUSH_SECOND: Final = frozenset({40})
SWEEP_HOUR: Final = frozenset({4})  # IST: `settings.CRON_TIMEZONE` (D-709)
SWEEP_MINUTE: Final = frozenset({34})


async def flush_api_requests(ctx: dict[str, Any]) -> int:
    del ctx
    moved = await activity.flush()
    if moved:
        log.info("api_requests_flushed", extra={"rows": moved})
    return moved


async def sweep_api_requests(ctx: dict[str, Any]) -> int:
    """Delete every account's requests past their 30 days.

    Under the fleet budget, resuming after the last account reached, and one account's
    failure is not the rest's: walked straight through every organization the sweep met
    `job_timeout` as the directory grew, and arq's cancellation left the same tail of the
    ordering past its retention every night. A truncated or failed pass alerts.
    """
    del ctx
    cutoff = activity.expiry_cutoff()
    tenants = await activity.sweep_directory()
    removed = probed = failed = 0
    async for tenant_id in resumed_walk("api_requests_sweep", tenants, WalkBudget()):
        probed += 1
        try:
            removed += await activity.sweep_tenant_expired(tenant_id, cutoff=cutoff)
        except Exception as exc:
            failed += 1
            log.warning(
                "api_requests_sweep_tenant_failed",
                extra={"tenant_id": str(tenant_id), "error": type(exc).__name__},
            )
    unreached = len(tenants) - probed
    if unreached or failed:
        alert(
            "WORKER_STALL",
            "api_requests_sweep_incomplete",
            detail=(
                f"the API activity retention sweep reached {probed} of {len(tenants)} "
                f"account(s) inside its time budget and failed on {failed}; the rest keep "
                "requests past 30 days until a later night reaches them"
            ),
        )
    log.info(
        "api_requests_swept",
        extra={"rows": removed, "unreached": unreached, "failed": failed},
    )
    return removed


__all__ = [
    "FLUSH_SECOND",
    "SWEEP_HOUR",
    "SWEEP_MINUTE",
    "flush_api_requests",
    "sweep_api_requests",
]
