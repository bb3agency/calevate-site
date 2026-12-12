"""Each paying client's own sub-account at the phone company (D-1126, `campaigns/carrier_accounts`).

- `create_carrier_account` (outbox, promised by `billing/first_payment` when an account first
  pays): makes the sub-account. Retried; the last failure is alarmed, and the client's first
  filing makes it anyway (`new_number_papers.send_papers`), so a lost job delays nothing.
- `check_carrier_accounts` (daily): each open account's sub-account is still there and switched
  on, and each closed account's is deleted once its grace window is over and nothing is left in it.
"""

from __future__ import annotations

import json
from typing import Any, Final
from uuid import UUID

from arq import Retry
from calevate_shared.backoff import ladder_delay_s
from sqlalchemy import text

from apps.api.campaigns.carrier_accounts import (
    CREATE_JOB,
    check_carrier_account,
    close_carrier_account,
    ensure_carrier_account,
    on_plivo,
)
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import WORKER_MAX_TRIES, job_try
from apps.api.db.session import admin_session
from apps.workers.fleet_walk import WalkBudget, resumed_walk

log = get_logger(__name__)

JOB_NAME: Final = CREATE_JOB
_RETRY_S: Final = (60.0, 300.0, 900.0)
#: 04:31 IST: a minute no other fleet-wide walk fires in.
CHECK_HOUR_IST: Final = 4
CHECK_MINUTE: Final = 31

#: Every account that may hold a sub-account, and whether it is closed past its grace window
#: (or erased): those are closed, the rest checked.
_DIRECTORY_SQL: Final = (
    "SELECT id, (closed_at IS NOT NULL AND (deleted_at IS NOT NULL OR erase_after <= now())) "
    "AS finished FROM organizations ORDER BY id"
)


async def create_carrier_account(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    tenant_id = UUID(str(payload["tenant_id"]))
    if not on_plivo():
        return "not_on_plivo"
    try:
        await ensure_carrier_account(tenant_id)
    except ProblemError as exc:
        if exc.code == "carrier_account_on_trial":
            # Paid since, then a trial began again: nothing is owed until it pays.
            return "on_trial"
        if exc.code == "account_closed":
            # Closed before this ran. Reopened, its first filing makes the sub-account.
            return "account_closed"
        return _retry_or_alarm(ctx, tenant_id, exc)
    except Exception as exc:
        return _retry_or_alarm(ctx, tenant_id, exc)
    return "kept"


def _retry_or_alarm(ctx: dict[str, Any], tenant_id: UUID, exc: Exception) -> str:
    attempt = job_try(ctx)
    log.warning(
        "carrier_account_not_created",
        extra={"tenant_id": str(tenant_id), "error": type(exc).__name__, "attempt": attempt},
    )
    if attempt < WORKER_MAX_TRIES:
        raise Retry(defer=ladder_delay_s(_RETRY_S, attempt)) from exc
    alert(
        "WORKER_TERMINAL",
        "carrier_account_not_created",
        detail=(
            "a client paid and its own sub-account at Plivo could not be made. Nothing is lost: "
            "it is made again before its first filing. If filings for it fail too, check our "
            "Plivo keys and sub-account limit (runbook: carriers, Plivo)."
        ),
        tenant_id=str(tenant_id),
    )
    return "failed"


async def check_carrier_accounts(ctx: dict[str, Any]) -> str:
    """Check every open account's sub-account, and close every finished one's."""
    tally = {"fine": 0, "enabled_again": 0, "missing": 0, "closed": 0, "waiting": 0, "failed": 0}
    if not on_plivo():
        return json.dumps(tally)
    async with admin_session() as directory:
        rows = (await directory.execute(text(_DIRECTORY_SQL))).all()
    finished = {UUID(str(row.id)): bool(row.finished) for row in rows}
    async for tenant_id in resumed_walk("carrier_accounts", list(finished), WalkBudget()):
        try:
            if finished[tenant_id]:
                outcome = await close_carrier_account(tenant_id)
                if outcome == "closed":
                    tally["closed"] += 1
                elif outcome in ("numbers_held", "still_holds"):
                    tally["waiting"] += 1
            else:
                checked = await check_carrier_account(tenant_id)
                if checked != "none":
                    tally[checked] += 1
        except ProblemError as exc:
            tally["failed"] += 1
            log.warning(
                "carrier_account_unchecked", extra={"tenant_id": str(tenant_id), "code": exc.code}
            )
    log.info("carrier_accounts_checked", extra=tally)
    return json.dumps(tally)


__all__ = ["JOB_NAME", "check_carrier_accounts", "create_carrier_account"]
