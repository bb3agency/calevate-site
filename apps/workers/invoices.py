"""Issue each client's monthly invoice once the month has closed (D-1131).

Daily. For every client it issues each closed IST month from `SERIES_START_MONTH` that has
charges, has not been issued, and ended at least `invoice_issue_delay_days` ago. Each
issue is one tenant transaction: the serial from the financial year's counter and the
issued document commit together (`billing/invoice_series.py`), so a failure leaves neither.

A month that may not be issued (a registered deployment missing a Rule 46 particular)
is skipped and alarmed, never issued without it, and asked again the next day. A client
that fails does not stop the others. Logs carry ids, never names or amounts (hard rule 6).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text

from apps.api.billing.invoice import SERIES_START_MONTH
from apps.api.billing.invoice_series import issue_due_at, issue_invoice
from apps.api.billing.plans import ist_billing_month
from apps.api.core.alerting import alert
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.session import admin_session, tenant_session
from apps.workers.fleet_walk import WalkBudget, resumed_walk

log = get_logger(__name__)

#: 03:xx IST (`settings.CRON_TIMEZONE`): after the month has turned over, before the
#: working day.
ISSUE_HOUR_IST: Final = 3
ISSUE_MINUTE: Final = 21

#: Every client not deleted: a suspended or closed account was still billed for the
#: months it used, and is owed their invoice.
_DIRECTORY = "SELECT id, created_at FROM organizations WHERE deleted_at IS NULL ORDER BY id"

_ISSUED_MONTHS = "SELECT month FROM issued_invoices WHERE tenant_id = :tid AND month >= :start"


def _next_month(month: str) -> str:
    year, mon = int(month[:4]), int(month[5:7])
    return f"{year + 1}-01" if mon == 12 else f"{year}-{mon + 1:02d}"


def months_due(*, opened: str, now: datetime, delay_days: int) -> list[str]:
    """Closed months, oldest first, whose invoice may be issued by `now`."""
    month = max(opened, SERIES_START_MONTH)
    current = ist_billing_month(now)
    due: list[str] = []
    while month < current and issue_due_at(month, delay_days=delay_days) <= now:
        due.append(month)
        month = _next_month(month)
    return due


async def issue_tenant(
    tenant_id: UUID, *, opened: str, now: datetime, delay_days: int
) -> dict[str, int]:
    """One client's unissued months. Each month is its own transaction."""
    counts = {"issued": 0, "blocked": 0}
    due = months_due(opened=opened, now=now, delay_days=delay_days)
    if not due:
        return counts
    async with tenant_session(tenant_id) as session:
        done = {
            str(row[0])
            for row in await session.execute(
                text(_ISSUED_MONTHS), {"tid": tenant_id, "start": due[0]}
            )
        }
    for month in due:
        if month in done:
            continue
        async with tenant_session(tenant_id) as session:
            outcome, blockers = await issue_invoice(
                session, tenant_id=tenant_id, month=month, now=now
            )
        if outcome == "issued":
            counts["issued"] += 1
        elif outcome == "blocked":
            counts["blocked"] += 1
            log.warning(
                "invoice_issue_blocked",
                extra={"tenant_id": str(tenant_id), "month": month, "blockers": list(blockers)},
            )
            alert(
                "WORKER_TERMINAL",
                "invoice_issue_blocked",
                detail=(
                    "a tax invoice cannot be issued until these are set: " + "; ".join(blockers)
                ),
            )
    return counts


async def issue_invoices(ctx: dict[str, Any]) -> str:
    """Daily. Issue every client's closed months that are due."""
    del ctx
    now = datetime.now(UTC)
    delay_days = get_settings().invoice_issue_delay_days
    async with admin_session() as directory:
        rows = (await directory.execute(text(_DIRECTORY))).all()
    opened = {UUID(str(row[0])): ist_billing_month(row[1]) for row in rows}

    budget = WalkBudget()
    counts = {"probed": 0, "issued": 0, "blocked": 0, "failed": 0}
    async for tenant_id in resumed_walk("issue_invoices", list(opened), budget):
        counts["probed"] += 1
        try:
            done = await issue_tenant(
                tenant_id, opened=opened[tenant_id], now=now, delay_days=delay_days
            )
        except Exception as exc:
            counts["failed"] += 1
            log.warning(
                "invoice_issue_tenant_failed",
                extra={"tenant_id": str(tenant_id), "error": type(exc).__name__},
            )
            continue
        counts["issued"] += done["issued"]
        counts["blocked"] += done["blocked"]

    unreached = len(opened) - counts["probed"]
    log.info("invoice_issue_sweep", extra={**counts, "unreached": unreached})
    if unreached:
        alert(
            "WORKER_DELIVERY",
            "invoice_issue_sweep_truncated",
            detail=(
                f"the invoice sweep reached {counts['probed']} of {len(opened)} client(s) "
                "inside its time budget; the rest are asked again tomorrow"
            ),
        )
    if counts["failed"]:
        alert(
            "WORKER_TERMINAL",
            "invoices_unissued",
            detail=f"{counts['failed']} client(s); retried on the next daily run",
        )
    return json.dumps(counts)


__all__ = [
    "ISSUE_HOUR_IST",
    "ISSUE_MINUTE",
    "issue_invoices",
    "issue_tenant",
    "months_due",
]
