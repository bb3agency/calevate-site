"""Razorpay background work (D-699): auto-recharge, reconciliation, client payment emails.

- `sweep_auto_recharge` (every five minutes): fails charges Razorpay never answered,
  reads the state of mandates whose `token.*` webhook has not arrived, withdraws the
  approval of a closed account or a member who left, and starts a
  recharge for each wallet below its threshold. One recharge in flight per tenant is a
  database fact (`ux_auto_recharge_charges_one_pending`), so two overlapping sweeps cannot
  double-charge.
- `reconcile_razorpay` (daily): `billing/reconciliation.reconcile`.
- `send_payment_notice` (outbox job `auto_recharge.PAYMENT_NOTICE_JOB`): the client email
  for a recharge started, captured or failed, a mandate confirmed or ended, and
  auto-recharge switched off, and a dispute decided (to the owners too). The words are the
  client's view: no internals, and Razorpay
  is named only as the payment gateway.

Every sweep is bounded: it walks `auto_recharge_settings` rows (opted-in tenants only),
never the whole fleet.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from arq import Retry
from calevate_shared.backoff import ladder_delay_s
from sqlalchemy import text

from apps.api.billing.auto_recharge import (
    due_tenants,
    expire_unanswered,
    maybe_start_recharge,
    pending_mandates,
    refresh_pending_mandate,
    standing_mandates,
    withdraw_orphaned_mandate,
)
from apps.api.billing.display import display_inr
from apps.api.billing.dispute_hold import dispute_hold_active
from apps.api.billing.payments import payment_capability
from apps.api.billing.reconciliation import reconcile
from apps.api.billing.service import get_balance, to_paise
from apps.api.core.alerting import alert
from apps.api.core.brand import PRODUCT
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import job_try
from apps.api.core.transport import EmailPurpose, get_transport
from apps.api.db.session import tenant_session, untenanted_session
from apps.workers.account_closure import account_recipients
from apps.workers.auth_email import CONSOLE_BASE
from apps.workers.email_render import from_text

log = get_logger(__name__)

#: Minutes past the hour the recharge sweep runs, clear of :00/:30.
AUTO_RECHARGE_MINUTES: Final = frozenset({2, 7, 12, 17, 22, 27, 32, 37, 42, 47, 52, 57})
#: The reconciliation's daily slot, 07:25 IST (`settings.CRON_TIMEZONE`, D-709), before the
#: working day.
RECONCILE_HOUR_IST: Final = 7
RECONCILE_MINUTE: Final = 25

_RETRY_S: Final = (60.0, 300.0, 900.0)


async def sweep_auto_recharge(ctx: dict[str, Any]) -> dict[str, int]:
    """One pass. A tenant whose recharge fails does not stop the others."""
    if not payment_capability().creates_orders:
        return {"skipped": 1}
    started = unconfirmed = expired = refreshed = withdrawn = failed = crashed = 0
    async with untenanted_session() as session:
        pending_tenants = [
            UUID(str(r[0]))
            for r in (
                await session.execute(
                    text(
                        "SELECT DISTINCT tenant_id FROM auto_recharge_charges "
                        "WHERE status = 'pending' ORDER BY tenant_id"
                    )
                )
            ).all()
        ]
    for tenant_id in pending_tenants:
        try:
            expired += await expire_unanswered(tenant_id)
        except Exception:
            # One tenant's failure must not stop every other wallet's recharge this tick.
            log.exception("auto_recharge_expire_crashed", extra={"tenant_id": str(tenant_id)})
            crashed += 1
    for tenant_id, customer_id, token_id in await pending_mandates():
        try:
            if await refresh_pending_mandate(tenant_id, customer_id, token_id):
                refreshed += 1
        except ProblemError:
            log.warning("auto_recharge_mandate_refresh_failed", extra={"tenant_id": str(tenant_id)})
        except Exception:
            log.exception(
                "auto_recharge_mandate_refresh_crashed", extra={"tenant_id": str(tenant_id)}
            )
            crashed += 1
    for tenant_id in await standing_mandates():
        try:
            withdrawn += await withdraw_orphaned_mandate(tenant_id)
        except ProblemError:
            log.warning("auto_recharge_mandate_not_withdrawn", extra={"tenant_id": str(tenant_id)})
        except Exception:
            log.exception(
                "auto_recharge_mandate_withdraw_crashed", extra={"tenant_id": str(tenant_id)}
            )
            crashed += 1
    for tenant_id in await due_tenants():
        try:
            outcome = await maybe_start_recharge(tenant_id)
        except Exception:
            log.exception("auto_recharge_start_crashed", extra={"tenant_id": str(tenant_id)})
            crashed += 1
            continue
        started += outcome == "started"
        unconfirmed += outcome == "unconfirmed"
        failed += outcome == "failed"
    # Caught per tenant so one wallet cannot stop the rest, which also means the job never
    # raises and no job-failure alarm sees them. A declined payment (`failed` above) is the
    # client's and is emailed to them; a crash is ours and is alarmed here.
    if crashed:
        alert(
            "WORKER_TERMINAL",
            "auto_recharge_sweep_crashed",
            detail=(
                f"{crashed} tenant step(s) of the auto-recharge sweep raised this tick; those "
                "wallets were not expired, refreshed or topped up. Read the "
                "auto_recharge_*_crashed log lines for the tenant ids."
            ),
        )
    failed += crashed
    return {
        "started": started,
        "unconfirmed": unconfirmed,
        "expired": expired,
        "refreshed": refreshed,
        "withdrawn": withdrawn,
        "failed": failed,
    }


async def reconcile_razorpay(ctx: dict[str, Any]) -> dict[str, int]:
    if not payment_capability().creates_orders:
        return {"skipped": 1}
    try:
        report = await reconcile()
    except ProblemError as exc:
        alert("WORKER_DELIVERY", "razorpay_reconciliation_failed", problem_code=exc.code)
        raise
    return {
        "payments": report.payments_seen,
        "refunds": report.refunds_seen,
        "credited_late": len(report.credited_late),
        "unexplained": len(report.unexplained),
    }


_SUBJECTS: Final = {
    "recharge_started": f"We are topping up your {PRODUCT} balance",
    "recharge_captured": f"Your {PRODUCT} balance has been topped up",
    "recharge_failed": "Your automatic top-up did not go through",
    "auto_recharge_disabled": "Auto-recharge is now off",
    "mandate_confirmed": "Automatic top-ups are approved",
    "mandate_ended": "Your automatic top-up approval has ended",
    "dispute_won": "Your payment dispute is resolved",
    "dispute_closed": "Your payment dispute is closed",
    "dispute_lost": "Your payment dispute is resolved",
}

#: The notices that end the hold `dispute_hold.DISPUTE_HOLD_REASON` announced. They go to
#: the account's owners as well as its billing address (`account_recipients`): the owner
#: is the person whose outbound calling was paused and who was promised this email.
_OWNER_KINDS: Final = frozenset({"dispute_won", "dispute_closed", "dispute_lost"})


def compose_dispute(
    kind: str, *, amount_inr: str | None, balance_inr: str, still_paused: bool, slug: str
) -> str:
    """A dispute's outcome, in the client's words: what happened to the payment, what it
    did to their credit, and whether outbound calling is back."""
    link = f"{CONSOLE_BASE}/c/{slug}/billing"
    held = Decimal(amount_inr) if amount_inr else Decimal(0)
    balance = f"Your balance is now {display_inr(balance_inr)}."
    if kind == "dispute_lost":
        lines = [
            "Your bank has decided the dispute: the payment goes back to you through your bank.",
            (
                f"So the {display_inr(held)} we held stays removed from your calling credit. "
                + balance
                if held > 0
                else "Your calling credit did not change. " + balance
            ),
        ]
    else:
        lines = [
            "Your bank has closed the dispute. The payment stands."
            if kind == "dispute_closed"
            else "Your bank has decided the dispute: the payment stands.",
            (
                f"The {display_inr(held)} we held is back in your calling credit. " + balance
                if held > 0
                else "Your calling credit did not change. " + balance
            ),
        ]
    lines.append(
        "Another payment is still disputed, so outbound calls stay paused until it is "
        "resolved. Incoming calls keep working."
        if still_paused
        else "Outbound calls are back on."
    )
    lines.append(f"See your credit at {link}.")
    return "\n\n".join(lines)


def compose(kind: str, *, amount_inr: str | None, reason: str | None, slug: str) -> str:
    """The email body for one notice, in the client's words."""
    link = f"{CONSOLE_BASE}/c/{slug}/billing"
    amount = display_inr(amount_inr) if amount_inr else "the recharge amount"
    if kind == "recharge_started":
        return (
            f"Your calling credit is below the level you set, so we are adding {amount} "
            "using the payment method you approved.\n\n"
            "Your bank or UPI app will send you a notice before the money is taken, as the "
            "rules for automatic payments require, and the payment usually completes within "
            "one to two days. Your calls keep running meanwhile.\n\n"
            f"To change or stop auto-recharge, go to {link}."
        )
    if kind == "recharge_captured":
        return f"{amount} has been added to your calling credit. The receipt is at {link}."
    if kind == "recharge_failed":
        return (
            f"We could not collect {amount} with your approved payment method, so your "
            "balance has not changed. Your calls keep running while you have credit.\n\n"
            f"You can add credit now, or check your payment method, at {link}."
        )
    if kind == "auto_recharge_disabled":
        return (
            f"{reason or 'Auto-recharge has been turned off.'}\n\n"
            f"Add credit yourself, or set up a payment method again, at {link}."
        )
    if kind == "mandate_confirmed":
        return (
            "Your payment method is approved for automatic top-ups. Turn auto-recharge on "
            f"and choose your amounts at {link}."
        )
    return (
        f"{reason or 'Your automatic top-up approval has ended.'} Auto-recharge is off.\n\n"
        f"You can approve a payment method again at {link}."
    )


async def send_payment_notice(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    tenant_id = UUID(str(payload["tenant_id"]))
    kind = str(payload["kind"])
    if kind not in _SUBJECTS:
        log.warning("payment_notice_unknown_kind", extra={"kind": kind})
        return "unknown_kind"
    if kind in _OWNER_KINDS:
        return await _send_dispute_notice(
            attempt=job_try(ctx), tenant_id=tenant_id, kind=kind, payload=payload
        )
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT billing_email, slug FROM organizations WHERE id = :tid"),
                {"tid": tenant_id},
            )
        ).first()
    if row is None:
        return "tenant_missing"
    billing_email, slug = row
    if not billing_email:
        alert("WORKER_DELIVERY", "payment_notice_no_billing_email", tenant_id=str(tenant_id))
        return "no_billing_email"
    body = compose(
        kind,
        amount_inr=payload.get("amount_inr"),
        reason=payload.get("reason"),
        slug=str(slug),
    )
    subject = _SUBJECTS[kind]
    message = from_text(
        subject=subject, preheader=subject, heading=subject, text=body, cta="Open billing"
    )
    transport = get_transport(EmailPurpose.BILLING)
    delivered = await asyncio.to_thread(
        lambda: transport.send(
            to=str(billing_email), subject=subject, body=message.text, html=message.html
        )
    )
    if not delivered:
        attempt = job_try(ctx)
        raise Retry(defer=ladder_delay_s(_RETRY_S, attempt))
    log.info("payment_notice_sent", extra={"tenant_id": str(tenant_id), "kind": kind})
    return "sent"


async def _send_dispute_notice(
    *, attempt: int, tenant_id: UUID, kind: str, payload: dict[str, Any]
) -> str:
    """The balance and the pause are read when the email is sent, not when it was promised,
    so a second dispute opened or closed meanwhile is told as it now stands. A retry runs
    only when no address accepted the message: retrying a partial send would mail the
    addresses that already have it a second time."""
    async with tenant_session(tenant_id) as session:
        slug = (
            await session.execute(
                text("SELECT slug FROM organizations WHERE id = :tid"), {"tid": tenant_id}
            )
        ).scalar()
        if slug is None:
            return "tenant_missing"
        recipients = await account_recipients(session, tenant_id=tenant_id)
        balance = (await get_balance(session, tenant_id=tenant_id)).amount_inr
        still_paused = await dispute_hold_active(session, tenant_id=tenant_id)
    if not recipients:
        alert("WORKER_DELIVERY", "payment_notice_no_billing_email", tenant_id=str(tenant_id))
        return "no_billing_email"
    subject = _SUBJECTS[kind]
    body = compose_dispute(
        kind,
        amount_inr=payload.get("amount_inr"),
        balance_inr=str(to_paise(balance)),
        still_paused=still_paused,
        slug=str(slug),
    )
    message = from_text(
        subject=subject, preheader=subject, heading=subject, text=body, cta="See your credit"
    )
    transport = get_transport(EmailPurpose.BILLING)
    delivered = 0
    for address in recipients:
        delivered += bool(
            await asyncio.to_thread(
                transport.send, to=address, subject=subject, body=message.text, html=message.html
            )
        )
    if not delivered:
        raise Retry(defer=ladder_delay_s(_RETRY_S, attempt))
    log.info(
        "payment_notice_sent",
        extra={
            "tenant_id": str(tenant_id),
            "kind": kind,
            "recipients": len(recipients),
            "delivered": delivered,
        },
    )
    return "sent"


__all__ = [
    "AUTO_RECHARGE_MINUTES",
    "RECONCILE_HOUR_IST",
    "RECONCILE_MINUTE",
    "compose",
    "compose_dispute",
    "reconcile_razorpay",
    "send_payment_notice",
    "sweep_auto_recharge",
]
