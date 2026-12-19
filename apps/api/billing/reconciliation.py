"""The daily comparison of Razorpay's payments, refunds and disputes with ours (D-699).

`GET /v1/payments` and `GET /v1/refunds` over the last `razorpay_reconciliation_days`
(`api/payments/fetch-all-payments.md`, `api/refunds/fetch-all.md`, read 9 Oct 2026, at
most 100 items a page), and for each:

- a CAPTURED payment that is ours and not on the ledger is credited now, through
  `payment_events.apply_captured` — the webhook's own path, onto the same ledger `ref`, so
  a late webhook afterwards is a replay. Alarm `razorpay_reconciliation_credited`.
- a captured payment we cannot attribute (no route, no notes) is unexplained.
- an AUTHORIZED payment of ours older than `UNCAPTURED_AFTER` is unexplained: auto-capture
  should have captured it, so the account's capture setting is wrong (runbook §1).
- a PROCESSED refund of one of our payments that is not on the ledger is recorded through
  `payments.credit_refund`, the webhook's own writer, which settles any credit set aside
  for it and takes it off the lots itself when nothing was set aside.
- a PENDING refund (the state before `processed` or `failed`,
  razorpay.com/docs/payments/refunds, read 18 Dec 2026) made on the dashboard, whose
  `refund.created` never reached us, has its
  credit set aside (`payments.hold_dashboard_refund`), as that event would have.

- a DISPUTE (`GET /v1/disputes`, read 19 Dec 2026) whose state differs from ours is applied
  through `disputes.apply_dispute_event`, the webhook's own writer: a lost
  `payment.dispute.created` would otherwise run out its respond-by date with nobody told.

Anything unexplained raises `razorpay_reconciliation_unexplained` with the ids. Settlements
(`GET /v1/settlements`) are counted and summed for the report and never acted on.

Nothing here reads a ledger across tenants: each fact is checked inside the owning tenant's
session, found through `razorpay_object_routes` or the payment's notes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text

from apps.api.admin.service import tenant_exists
from apps.api.billing.disputes import apply_dispute_event, dispute_tenant, extract_dispute
from apps.api.billing.payment_events import apply_captured
from apps.api.billing.payment_objects import route_for
from apps.api.billing.payments import (
    NOTES_PACK_KEY,
    NOTES_TENANT_KEY,
    SUPPORTED_CURRENCY,
    CapturedPayment,
    RefundEvent,
    claim_of_failed_refund,
    credit_refund,
    hold_dashboard_refund,
    note,
    paise_to_inr,
    release_dashboard_refund_hold,
    release_refund_claim,
)
from apps.api.billing.razorpay_api import (
    ProviderPayment,
    ProviderRefundRow,
    RazorpayApi,
    razorpay_api,
)
from apps.api.billing.service import find_entry_by_ref, find_topup
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session

log = get_logger(__name__)

#: An authorised payment auto-capture has not captured after this long is a finding.
UNCAPTURED_AFTER: Final = timedelta(hours=1)
#: How far back disputes are read. They are found by the day they were raised and change for
#: weeks after it, so the payments' window of a few days would stop seeing an open one.
DISPUTE_LOOKBACK: Final = timedelta(days=120)
#: The webhook event whose effect each listed status stands for; any other state carries its
#: own name (`webhooks/disputes.md`).
_DISPUTE_EVENT: Final = {"open": "payment.dispute.created"}
#: At most this many ids in one alarm.
_ID_LIMIT: Final = 10


@dataclass
class ReconciliationReport:
    window_days: int
    payments_seen: int = 0
    refunds_seen: int = 0
    credited_late: list[str] = field(default_factory=list)
    refunds_recorded_late: list[str] = field(default_factory=list)
    #: Failed refunds whose claim this pass released (their webhook never arrived).
    refunds_failed_late: list[str] = field(default_factory=list)
    #: Dashboard refunds still processing whose credit this pass set aside.
    refunds_held_late: list[str] = field(default_factory=list)
    #: Disputes whose state we had not heard of.
    disputes_recorded_late: list[str] = field(default_factory=list)
    unexplained: list[str] = field(default_factory=list)
    settlements: int = 0
    settled_inr: Decimal = Decimal("0.00")


def _tenant_of_notes(notes: dict[str, str]) -> UUID | None:
    try:
        raw = note(notes, NOTES_TENANT_KEY)
        return UUID(raw) if raw else None
    except ValueError:
        return None


async def _tenant_of(payment: ProviderPayment) -> UUID | None:
    route = await route_for(payment.order_id)
    return route.tenant_id if route is not None else _tenant_of_notes(payment.notes)


async def _release_failed_refund(
    refund: ProviderRefundRow, *, tenant_id: UUID, report: ReconciliationReport
) -> None:
    """A refund Razorpay lists as failed whose `refund.failed` delivery never reached us.

    Its claim on the payment's refund ceiling was still live, so every later refund of a
    different amount was refused as exceeding what is left, and nobody was told the refund
    did not happen. The same release `payment_events.apply_refund_failed` makes, found
    from the listing instead of the webhook; a claim already released is not found again
    (`claim_of_failed_refund` reads live claims only), so the next pass is silent."""
    event = RefundEvent(
        refund_id=refund.refund_id,
        payment_id=refund.payment_id,
        tenant_id=tenant_id,
        amount_inr=paise_to_inr(refund.amount_paise),
        currency=SUPPORTED_CURRENCY,
    )
    ours = _tenant_of_notes(refund.notes) is not None
    async with tenant_session(tenant_id) as session:
        key = await claim_of_failed_refund(
            session, tenant_id=tenant_id, refund=event, issued_by_us=ours
        )
        if key is None:
            if not ours:
                # A dashboard refund: give back what its `refund.created` set aside. Not
                # alarmed again: the webhook or an earlier pass already reported it.
                await release_dashboard_refund_hold(session, refund=event)
            return
        await release_refund_claim(
            session, tenant_id=tenant_id, refund_key=key, refund_id=refund.refund_id
        )
    report.refunds_failed_late.append(refund.refund_id)
    alert(
        "ROUTE_HANDLER",
        "razorpay_refund_failed",
        detail="A refund could not be processed by Razorpay (found by the daily "
        "reconciliation). Nothing left the client's wallet; issue it again or pay it by "
        "bank transfer.",
        tenant_id=str(tenant_id),
        refund_id=refund.refund_id,
    )


async def _hold_pending_refund(
    refund: ProviderRefundRow, *, tenant_id: UUID, report: ReconciliationReport
) -> None:
    """A dashboard refund still processing: set its credit aside if `refund.created` did
    not. A payment with no top-up on this wallet moves no credit."""
    event = RefundEvent(
        refund_id=refund.refund_id,
        payment_id=refund.payment_id,
        tenant_id=tenant_id,
        amount_inr=paise_to_inr(refund.amount_paise),
        currency=SUPPORTED_CURRENCY,
    )
    async with tenant_session(tenant_id) as session:
        paid = await find_topup(session, tenant_id=tenant_id, ref=refund.payment_id)
        if paid is None:
            return
        if await hold_dashboard_refund(session, refund=event, paid_entry_id=paid.entry_id):
            report.refunds_held_late.append(refund.refund_id)


async def _check_dispute(
    entity: dict[str, Any], report: ReconciliationReport, *, api: RazorpayApi, recent: int
) -> None:
    """`recent`: the payments' window. A dispute we cannot place is reported while it is that
    new, and not on every morning of the far longer window disputes are read over."""
    raised_at = entity.get("created_at")
    is_new = not isinstance(raised_at, int) or raised_at >= recent
    try:
        dispute = extract_dispute({"payload": {"dispute": {"entity": entity}}})
    except ProblemError as exc:
        log.warning("razorpay_reconciliation_dispute_unread", extra={"code": exc.code})
        if is_new:
            report.unexplained.append(f"dispute:{str(entity.get('id'))[:40]}")
        return
    tenant_id = await dispute_tenant(dispute.dispute_id)
    if tenant_id is None:
        try:
            tenant_id = await _tenant_of(await api.fetch_payment(dispute.payment_id))
        except ProblemError:
            tenant_id = None
    if tenant_id is None:
        if is_new:
            report.unexplained.append(f"dispute:{dispute.dispute_id}")
        return
    async with tenant_session(tenant_id) as session:
        if not await tenant_exists(session, tenant_id):
            # Notes are set in the payer's browser and can name an account that is not here.
            if is_new:
                report.unexplained.append(f"dispute:{dispute.dispute_id}")
            return
        held = (
            await session.execute(
                text("SELECT status, phase FROM payment_disputes WHERE dispute_id = :d"),
                {"d": dispute.dispute_id},
            )
        ).first()
        if held is not None and held.status == dispute.status and held.phase == dispute.phase:
            return
        outcome = await apply_dispute_event(
            session,
            tenant_id=tenant_id,
            event=_DISPUTE_EVENT.get(dispute.status, f"payment.dispute.{dispute.status}"),
            dispute=dispute,
        )
    if outcome != "stale":
        report.disputes_recorded_late.append(dispute.dispute_id)


async def reconcile(*, now: datetime | None = None) -> ReconciliationReport:
    """One pass. Raises nothing for a single bad row; a provider failure propagates (the
    worker retries the whole pass)."""
    at = now or datetime.now(UTC)
    days = get_settings().razorpay_reconciliation_days
    since, until = int((at - timedelta(days=days)).timestamp()), int(at.timestamp())
    report = ReconciliationReport(window_days=days)
    api = razorpay_api()

    payments = await api.list_payments(since=since, until=until)
    report.payments_seen = len(payments)
    by_id = {p.payment_id: p for p in payments}
    for payment in payments:
        await _check_payment(payment, report, at=at)

    refunds = await api.list_refunds(since=since, until=until)
    report.refunds_seen = len(refunds)
    for refund in refunds:
        if (
            refund.status not in ("processed", "failed", "pending")
            or refund.currency != SUPPORTED_CURRENCY
        ):
            continue
        if refund.status == "pending" and _tenant_of_notes(refund.notes) is not None:
            # Ours: its credit was set aside when it was claimed.
            continue
        tenant_id = _tenant_of_notes(refund.notes)
        if tenant_id is None:
            # A refund made on the dashboard names no account; its payment does. A refund is
            # usually days after its payment, so the payment is fetched when the window
            # above did not list it.
            original = by_id.get(refund.payment_id)
            if original is None:
                try:
                    original = await api.fetch_payment(refund.payment_id)
                except ProblemError:
                    if refund.status == "processed":
                        report.unexplained.append(f"refund:{refund.refund_id}")
                    continue
            tenant_id = await _tenant_of(original)
        if tenant_id is None:
            if refund.status == "processed":
                report.unexplained.append(f"refund:{refund.refund_id}")
            continue
        if refund.status == "failed":
            await _release_failed_refund(refund, tenant_id=tenant_id, report=report)
            continue
        if refund.status == "pending":
            await _hold_pending_refund(refund, tenant_id=tenant_id, report=report)
            continue
        async with tenant_session(tenant_id) as session:
            if await find_entry_by_ref(
                session, tenant_id=tenant_id, reason="refund", ref=refund.refund_id
            ):
                continue
            if await find_topup(session, tenant_id=tenant_id, ref=refund.payment_id) is None:
                report.unexplained.append(f"refund:{refund.refund_id}")
                continue
            await credit_refund(
                session,
                refund=RefundEvent(
                    refund_id=refund.refund_id,
                    payment_id=refund.payment_id,
                    tenant_id=tenant_id,
                    amount_inr=paise_to_inr(refund.amount_paise),
                    currency=SUPPORTED_CURRENCY,
                ),
            )
        report.refunds_recorded_late.append(refund.refund_id)

    disputes_since = int((at - DISPUTE_LOOKBACK).timestamp())
    for entity in await api.list_disputes(since=disputes_since, until=until):
        await _check_dispute(entity, report, api=api, recent=since)

    settlements = await api.list_settlements(since=since, until=until)
    report.settlements = len(settlements)
    report.settled_inr = sum((Decimal(s.amount_paise) / 100 for s in settlements), Decimal("0.00"))

    _raise_alarms(report)
    log.info(
        "razorpay_reconciliation_done",
        extra={
            "payments": report.payments_seen,
            "refunds": report.refunds_seen,
            "credited_late": len(report.credited_late),
            "refunds_late": len(report.refunds_recorded_late),
            "disputes_late": len(report.disputes_recorded_late),
            "unexplained": len(report.unexplained),
            "settlements": report.settlements,
            "settled_inr": str(report.settled_inr),
        },
    )
    return report


async def _check_payment(
    payment: ProviderPayment, report: ReconciliationReport, *, at: datetime
) -> None:
    if payment.currency != SUPPORTED_CURRENCY:
        return
    if payment.status == "authorized":
        created = datetime.fromtimestamp(payment.created_at, UTC)
        if at - created > UNCAPTURED_AFTER and await _tenant_of(payment) is not None:
            report.unexplained.append(f"uncaptured:{payment.payment_id}")
        return
    if not payment.took_money:
        return
    route = await route_for(payment.order_id)
    tenant_id = route.tenant_id if route is not None else _tenant_of_notes(payment.notes)
    if tenant_id is None:
        report.unexplained.append(f"unattributed:{payment.payment_id}")
        return
    async with tenant_session(tenant_id) as session:
        on_ledger = await find_topup(session, tenant_id=tenant_id, ref=payment.payment_id)
    if on_ledger is not None:
        if on_ledger.amount_inr != paise_to_inr(payment.amount_paise):
            report.unexplained.append(f"amount:{payment.payment_id}")
        return
    captured = CapturedPayment(
        payment_id=payment.payment_id,
        tenant_id=tenant_id,
        amount_inr=paise_to_inr(payment.amount_paise),
        currency=SUPPORTED_CURRENCY,
        pack_id=note(payment.notes, NOTES_PACK_KEY),
        order_id=payment.order_id,
        international=payment.international,
        token_id=payment.token_id,
    )
    try:
        result = await apply_captured(
            None, event="reconciliation", event_id=None, payment=captured, route=route
        )
    except ProblemError as exc:
        log.warning(
            "razorpay_reconciliation_refused",
            extra={"payment_id": payment.payment_id, "code": exc.code},
        )
        report.unexplained.append(f"{exc.code}:{payment.payment_id}")
        return
    if result.status == "credited":
        report.credited_late.append(payment.payment_id)


def _raise_alarms(report: ReconciliationReport) -> None:
    if (
        report.credited_late
        or report.refunds_recorded_late
        or report.refunds_held_late
        or report.disputes_recorded_late
    ):
        alert(
            "WORKER_DELIVERY",
            "razorpay_reconciliation_credited",
            detail="Reconciliation recorded payments, refunds or disputes whose webhook never "
            "arrived. "
            "Check the webhook URL and events in the Razorpay dashboard.",
            payments=",".join(report.credited_late[:_ID_LIMIT]),
            refunds=",".join(report.refunds_recorded_late[:_ID_LIMIT]),
            refunds_held=",".join(report.refunds_held_late[:_ID_LIMIT]),
            disputes=",".join(report.disputes_recorded_late[:_ID_LIMIT]),
        )
    if report.unexplained:
        alert(
            "WORKER_DELIVERY",
            "razorpay_reconciliation_unexplained",
            detail="Razorpay holds payments or refunds the ledger cannot explain. "
            "Resolve each by hand: runbooks/topup-payments.md §5.",
            ids=",".join(report.unexplained[:_ID_LIMIT]),
        )


__all__ = ["UNCAPTURED_AFTER", "ReconciliationReport", "reconcile"]
