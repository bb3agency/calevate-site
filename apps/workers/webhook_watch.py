"""Is a webhook we set up still reaching us and being accepted?

Reads what `ops/webhook_status` shows and alarms on two states: several vendor-signed
deliveries refused in a row, and a silence after something the vendor reports back on. Only
where silence means something: every email we send is owed a report, so Resend's is timed here.
Payments have their own watch (`topup_settlement`, then the daily reconciliation), calls their
sweeps (`carrier_reconcile`, the engine poller), complaints theirs (`carrier_complaints`), and a
WhatsApp template's verdict its direct check (`whatsapp_meta.check_whatsapp_template`).

Board alarms, never mail: the headers that make a delivery look signed can be sent by anyone.
"""

from __future__ import annotations

import json
from typing import Any, Final

from whyb_shared.calling_window import IST

from apps.api.core.alerting import alert, resolve_alert
from apps.api.core.logging import get_logger
from apps.api.db.session import untenanted_session
from apps.api.ops.webhook_status import REASONS, HookStatus, statuses

log = get_logger(__name__)

WATCH_MINUTES: Final = frozenset({9, 39})
#: The hooks whose silence is timed here, so the only ones whose silence this may call over.
TIMED: Final = frozenset({"resend"})


def _raise(status: HookStatus) -> str | None:
    hook, notes = status.definition, status.notes
    if status.state == "refusing":
        reason = REASONS.get(notes.refused_reason or "", "The reason was not recorded.")
        alert(
            "WORKER_STALL",
            "webhook_refusing",
            detail=f"{hook.name}: the last {notes.refused_in_a_row} reports were refused. "
            f"{reason} Operations, Webhooks shows it.",
            episode=hook.key,
            hook=hook.key,
        )
        return "refusing"
    if status.state == "silent" and status.quiet_since is not None:
        since = status.quiet_since.astimezone(IST).strftime("%d %b, %H:%M IST")
        alert(
            "WORKER_STALL",
            "webhook_silent",
            detail=f"{hook.name}: nothing heard since {since}, though we did things it reports "
            "on. Check that the webhook is on at the vendor: Operations, Webhooks.",
            episode=hook.key,
            hook=hook.key,
        )
        return "silent"
    return None


async def watch_webhooks(ctx: dict[str, Any]) -> str:
    async with untenanted_session() as session:
        found = await statuses(session)
    raised: dict[str, str] = {}
    for status in found:
        what = _raise(status)
        if what is not None:
            raised[status.definition.key] = what
        if status.state == "receiving":
            key = status.definition.key
            resolve_alert("WORKER_STALL", "webhook_refusing", episode=key)
            if key in TIMED:
                resolve_alert("WORKER_STALL", "webhook_silent", episode=key)
    log.info("webhooks_watched", extra={"raised": sorted(raised)})
    return json.dumps(raised)


__all__ = ["WATCH_MINUTES", "watch_webhooks"]
