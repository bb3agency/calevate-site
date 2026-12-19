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
from sqlalchemy import text
from whyb_shared.backoff import ladder_delay_s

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
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import job_try
from apps.api.core.transport import EmailPurpose, get_transport
from apps.api.db.session import tenant_session, untenanted_session
from apps.workers.account_closure import account_recipients
from apps.workers.auth_email import CONSOLE_BASE
from apps.workers.email_render import Email, account_reason, billing_reason, product_email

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


async def reconcile_razorpay(
    ctx: dict[str, Any], payload: dict[str, Any] | None = None
) -> dict[str, int]:
    """Daily, and at once when a delivery arrives signed with a secret we replaced
    (`billing/payment_routes.razorpay_webhook`)."""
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
        "disputes_late": len(report.disputes_recorded_late),
        "unexplained": len(report.unexplained),
    }


#: The notices about automatic top-ups, which go to the billing address alone.
_TOP_UP_KINDS: Final = frozenset(
    {
        "recharge_started",
        "recharge_captured",
        "recharge_failed",
        "auto_recharge_disabled",
        "mandate_confirmed",
        "mandate_ended",
    }
)

#: The notices that end the hold `dispute_hold.DISPUTE_HOLD_REASON` announced. They go to
#: the account's owners as well as its billing address (`account_recipients`): the owner
#: is the person whose outbound calling was paused and who was promised this email.
_OWNER_KINDS: Final = frozenset({"dispute_won", "dispute_closed", "dispute_lost"})


def compose_dispute(
    kind: str,
    *,
    amount_inr: str | None,
    balance_inr: str,
    still_paused: bool,
    business: str,
    slug: str,
) -> Email:
    """A dispute's outcome, in the client's words: what happened to the payment, what it
    did to their credit, and whether outbound calling is back."""
    held = Decimal(amount_inr) if amount_inr else Decimal(0)
    balance = f"Your balance is now {display_inr(balance_inr)}."
    heading = "Your payment dispute is resolved"
    if kind == "dispute_lost":
        outcome = (
            "Your bank has decided the dispute: the payment goes back to you through your bank."
        )
        credit = f"So the {display_inr(held)} we held stays removed from your calling credit."
    else:
        outcome = "Your bank has decided the dispute: the payment stands."
        credit = f"The {display_inr(held)} we held is back in your calling credit."
        if kind == "dispute_closed":
            heading = "Your payment dispute is closed"
            outcome = "Your bank has closed the dispute. The payment stands."
    if held <= 0:
        credit = "Your calling credit did not change."
    return product_email(
        subject=heading,
        preheader=outcome,
        heading=heading,
        lines=[
            outcome,
            f"{credit} {balance}",
            "Another payment is still disputed, so outbound calls stay paused until it is "
            "resolved. Incoming calls keep working."
            if still_paused
            else "Outbound calls are back on.",
        ],
        cta="See your credit",
        url=f"{CONSOLE_BASE}/c/{slug}/billing",
        reason=account_reason(business),
    )


def compose(
    kind: str, *, amount_inr: str | None, reason: str | None, business: str, slug: str
) -> Email:
    """The email for one automatic top-up notice, in the client's words."""
    known = display_inr(amount_inr) if amount_inr else None
    amount = known or "the recharge amount"
    cta = "Open billing"
    if kind == "recharge_started":
        subject = f"Topping up your balance: {known}" if known else "Topping up your balance"
        heading = "Top-up in progress"
        lines = [
            f"Your calling credit is below the level you set, so we are adding {amount} with "
            "the payment method you approved.",
            "Your bank or UPI app will send you a notice before the money is taken, as the "
            "rules for automatic payments require. The payment usually completes within one "
            "to two days, and your calls keep running meanwhile.",
            "You can change or stop auto-recharge on your billing page.",
        ]
    elif kind == "recharge_captured":
        subject = f"Payment received: {known}" if known else "Payment received"
        heading = "Payment received"
        lines = [
            f"We added {amount} to your calling credit.",
            "The receipt is on your billing page.",
        ]
    elif kind == "recharge_failed":
        subject = "Your automatic top-up didn't go through"
        heading = "Top-up failed"
        lines = [
            f"We could not collect {amount} with your approved payment method, so your balance "
            "has not changed.",
            "Your calls keep running while you have credit. Add credit now, or check your "
            "payment method.",
        ]
        cta = "Add credit"
    elif kind == "auto_recharge_disabled":
        subject = heading = "Auto-recharge is off"
        lines = [
            reason or "Auto-recharge has been turned off.",
            "Add credit yourself, or set up a payment method again.",
        ]
    elif kind == "mandate_confirmed":
        # Approving a payment method does not turn auto-recharge on: that is a second step.
        subject = "Automatic top-ups approved"
        heading = "Your payment method is approved"
        lines = [
            "Your payment method is approved for automatic top-ups.",
            "Turn auto-recharge on and choose your amounts on your billing page.",
        ]
    else:
        subject = "Your automatic top-up approval has ended"
        heading = "Automatic top-ups are off"
        lines = [
            f"{reason or 'Your automatic top-up approval has ended.'} Auto-recharge is off.",
            "Approve a payment method again to keep your balance topped up.",
        ]
    return product_email(
        subject=subject,
        preheader=lines[0],
        heading=heading,
        lines=lines,
        facts=[("Amount", known)] if known else [],
        cta=cta,
        url=f"{CONSOLE_BASE}/c/{slug}/billing",
        reason=billing_reason(business),
    )


async def send_payment_notice(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    tenant_id = UUID(str(payload["tenant_id"]))
    kind = str(payload["kind"])
    if kind not in _TOP_UP_KINDS | _OWNER_KINDS:
        log.warning("payment_notice_unknown_kind", extra={"kind": kind})
        return "unknown_kind"
    if kind in _OWNER_KINDS:
        return await _send_dispute_notice(
            attempt=job_try(ctx), tenant_id=tenant_id, kind=kind, payload=payload
        )
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text("SELECT billing_email, slug, name FROM organizations WHERE id = :tid"),
                {"tid": tenant_id},
            )
        ).first()
    if row is None:
        return "tenant_missing"
    billing_email, slug, business = row
    if not billing_email:
        alert("WORKER_DELIVERY", "payment_notice_no_billing_email", tenant_id=str(tenant_id))
        return "no_billing_email"
    message = compose(
        kind,
        amount_inr=payload.get("amount_inr"),
        reason=payload.get("reason"),
        business=str(business),
        slug=str(slug),
    )
    transport = get_transport(EmailPurpose.BILLING)
    delivered = await asyncio.to_thread(
        lambda: transport.send(
            to=str(billing_email),
            subject=message.subject,
            body=message.text,
            html=message.html,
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
        org = (
            await session.execute(
                text("SELECT slug, name FROM organizations WHERE id = :tid"), {"tid": tenant_id}
            )
        ).first()
        if org is None:
            return "tenant_missing"
        recipients = await account_recipients(session, tenant_id=tenant_id)
        balance = (await get_balance(session, tenant_id=tenant_id)).amount_inr
        still_paused = await dispute_hold_active(session, tenant_id=tenant_id)
    if not recipients:
        alert("WORKER_DELIVERY", "payment_notice_no_billing_email", tenant_id=str(tenant_id))
        return "no_billing_email"
    message = compose_dispute(
        kind,
        amount_inr=payload.get("amount_inr"),
        balance_inr=str(to_paise(balance)),
        still_paused=still_paused,
        business=str(org[1]),
        slug=str(org[0]),
    )
    transport = get_transport(EmailPurpose.BILLING)
    delivered = 0
    for address in recipients:
        delivered += bool(
            await asyncio.to_thread(
                transport.send,
                to=address,
                subject=message.subject,
                body=message.text,
                html=message.html,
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
