"""What each verified Razorpay event does (D-699); the receiver is `payment_routes`.

Everything here runs AFTER the signature has verified, and none of it calls Razorpay: each
handler is database work in one transaction (the inbox claim, the ledger, the state rows,
the audit row and any outbox notice commit together), so the 200 goes back well inside
Razorpay's 5-second window (`webhooks/best-practices.md`, read 9 Oct 2026) and anything
slow — an email, an alert mail — is the outbox's or the alert thread's.

Dedupe is two layers, as before: the inbox, keyed on Razorpay's `x-razorpay-event-id` when
the delivery carries one and on `<event>:<object id>` when it does not, and the ledger's
own `ref` under `lock_tenant_credits`, which is the guarantee.

`apply_captured` is ALSO the reconciliation's credit path (`billing/reconciliation.py`), so
a payment whose webhook was lost is credited by exactly the code that would have credited
it, and lands on the same ledger `ref`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Final, Literal
from uuid import UUID

from apps.api.admin.service import tenant_exists
from apps.api.billing.auto_recharge import (
    apply_token_status,
    note_mandate_payment,
    settle_charge,
    token_status_of_event,
)
from apps.api.billing.disputes import apply_dispute_event, extract_dispute
from apps.api.billing.payment_objects import (
    AUTO_RECHARGE,
    MANDATE,
    PLATFORM_FEE,
    ObjectRoute,
    route_for,
    verify_order,
)
from apps.api.billing.payments import (
    NOTES_TENANT_KEY,
    PROVIDER,
    CapturedPayment,
    RefundEvent,
    claim_of_failed_refund,
    credit_captured_payment,
    credit_refund,
    extract_captured_payment,
    extract_refund,
    find_topup,
    hold_dashboard_refund,
    note,
    payment_attempt_ids,
    payment_order_id,
    release_dashboard_refund_hold,
    release_refund_claim,
)
from apps.api.billing.platform_fee import charge_for_order, paid_with, record_payment
from apps.api.billing.service import get_balance, to_paise
from apps.api.billing.wallet import settle_attempt
from apps.api.compliance.audit import write_audit
from apps.api.core.alerting import alert
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.db.session import tenant_session
from apps.api.reliability.service import body_hash, claim_inbox_event, mark_inbox_processed

log = get_logger(__name__)

EventStatus = Literal[
    "credited",
    "refunded",
    "duplicate",
    "failed",
    "ignored",
    "authorized",
    "refund_failed",
    "refund_held",
    "unattributed",
    "mandate",
    "dispute",
    "fee_paid",
    "reconciling",
]

_UNKNOWN_TENANT: Final = "razorpay_unknown_tenant"
#: The refusal for a signed event whose tenant is not here: none resolved, or an id that
#: is absent or erased. The signature already proves Razorpay sent it, so it is not a
#: forgery signal. The receiver acknowledges it rather than answering 4xx, because no
#: redelivery can make the tenant appear and Razorpay disables a webhook that keeps
#: failing for 24 hours (https://razorpay.com/docs/webhooks/best-practices/, read
#: 10 Nov 2026).
UNKNOWN_TENANT_CODE: Final = "payment_tenant_unknown"
#: A signed event naming no account of ours; `payment_routes` acknowledges it with an alarm.
UNATTRIBUTED_CODE: Final = "payment_tenant_unresolved"


@dataclass(frozen=True, slots=True)
class EventResult:
    status: EventStatus
    payment_id: str | None = None
    entry_id: UUID | None = None
    amount_inr: Decimal | None = None
    balance_inr: Decimal | None = None


def _entity(envelope: Any, name: str) -> dict[str, Any] | None:
    if not isinstance(envelope, dict):
        return None
    payload = envelope.get("payload")
    holder = payload.get(name) if isinstance(payload, dict) else None
    entity = holder.get("entity") if isinstance(holder, dict) else None
    return entity if isinstance(entity, dict) else None


def _notes_tenant(entity: dict[str, Any] | None) -> UUID | None:
    notes = entity.get("notes") if entity else None
    raw = note(notes, NOTES_TENANT_KEY)
    try:
        return UUID(str(raw)) if raw else None
    except ValueError:
        return None


def _unknown_tenant() -> ProblemError:
    alert("ROUTE_HANDLER", _UNKNOWN_TENANT)
    return ProblemError(
        kind="not_found",
        code=UNKNOWN_TENANT_CODE,
        title="Organization not found",
        detail="This payment names an account we could not find.",
        remediation="Reconcile it by hand: runbooks/topup-payments.md.",
    )


async def _require_tenant(session: Any, tenant_id: UUID) -> None:
    if not await tenant_exists(session, tenant_id):
        raise _unknown_tenant()


async def apply_captured(
    envelope: Any,
    *,
    event: str,
    event_id: str | None,
    ip: str | None = None,
    payment: CapturedPayment | None = None,
    route: ObjectRoute | None = None,
) -> EventResult:
    """A captured payment → one `credit_ledger` top-up and its side effects.

    The reconciliation passes `payment`/`route` it already read from the API, and no
    envelope inbox key (the ledger ref is the guarantee there).
    """
    if payment is None:
        route = await route_for(payment_order_id(envelope))
        payment = extract_captured_payment(
            envelope, tenant_hint=None if route is None else route.tenant_id
        )
    verify_order(payment, route)
    if route is not None and route.purpose == PLATFORM_FEE:
        return await _apply_fee_payment(envelope, event=event, event_id=event_id, payment=payment)
    async with tenant_session(payment.tenant_id) as session:
        await _require_tenant(session, payment.tenant_id)
        claim = None
        if envelope is not None:
            claim = await claim_inbox_event(
                session,
                provider=PROVIDER,
                event_key=event_id or f"{event}:{payment.payment_id}",
                payload_hash=body_hash(
                    {
                        "payment_id": payment.payment_id,
                        "tenant_id": str(payment.tenant_id),
                        "amount_inr": str(payment.amount_inr),
                        "currency": payment.currency,
                    }
                ),
                event_name=event,
            )
            if claim.state == "duplicate":
                existing = await find_topup(
                    session, tenant_id=payment.tenant_id, ref=payment.payment_id
                )
                balance = await get_balance(session, tenant_id=payment.tenant_id)
                return EventResult(
                    status="duplicate",
                    payment_id=payment.payment_id,
                    entry_id=existing[0] if existing else None,
                    amount_inr=to_paise(existing[1]) if existing else None,
                    balance_inr=to_paise(balance.amount_inr),
                )

        result = await credit_captured_payment(session, payment=payment, ip=ip)
        # The attempt is marked in the SAME transaction as the credit, so the client's
        # screen and wallet cannot disagree. `captured` is terminal in `settle_attempt`.
        if payment.order_id is not None:
            await settle_attempt(
                session,
                tenant_id=payment.tenant_id,
                order_id=payment.order_id,
                payment_id=payment.payment_id,
                status="captured",
            )
        if route is not None and route.purpose == MANDATE and payment.order_id is not None:
            await note_mandate_payment(
                session,
                tenant_id=payment.tenant_id,
                order_id=payment.order_id,
                token_id=payment.token_id,
            )
        if route is not None and route.purpose == AUTO_RECHARGE and payment.order_id is not None:
            await settle_charge(
                session,
                tenant_id=payment.tenant_id,
                order_id=payment.order_id,
                payment_id=payment.payment_id,
                captured=True,
            )
        if payment.international and result.recorded:
            # Credited: the money is real. Alarmed: international cards should be off on
            # the account (`runbooks/topup-payments.md` §1).
            alert(
                "ROUTE_HANDLER",
                "razorpay_international_payment",
                detail="An international-card payment was captured although international "
                "payments should be disabled on the Razorpay account.",
                payment_id=payment.payment_id,
            )
        if claim is not None:
            await mark_inbox_processed(session, row_id=claim.row_id)
    return EventResult(
        status="credited" if result.recorded else "duplicate",
        payment_id=payment.payment_id,
        entry_id=result.entry_id,
        amount_inr=to_paise(payment.amount_inr),
        balance_inr=to_paise(result.balance.amount_inr),
    )


async def _apply_fee_payment(
    envelope: Any, *, event: str, event_id: str | None, payment: CapturedPayment
) -> EventResult:
    """A captured payment for a monthly platform fee (D-707): one `monthly_fee_payments`
    row and NOTHING on the wallet. The fee is a separate payment by decision, so this
    branch never reaches `credit_captured_payment`.

    Matched to the fee by the order we opened for it, never by the notes alone; a fee
    order we cannot match is real money we cannot place, so it alarms and refuses."""
    async with tenant_session(payment.tenant_id) as session:
        await _require_tenant(session, payment.tenant_id)
        claim = None
        if envelope is not None:
            claim = await claim_inbox_event(
                session,
                provider=PROVIDER,
                event_key=event_id or f"{event}:{payment.payment_id}",
                payload_hash=body_hash(
                    {
                        "payment_id": payment.payment_id,
                        "tenant_id": str(payment.tenant_id),
                        "amount_inr": str(payment.amount_inr),
                        "currency": payment.currency,
                    }
                ),
                event_name=event,
            )
            if claim.state == "duplicate":
                return EventResult(status="duplicate", payment_id=payment.payment_id)
        charge = (
            None
            if payment.order_id is None
            else await charge_for_order(
                session, tenant_id=payment.tenant_id, order_id=payment.order_id
            )
        )
        if charge is None:
            alert(
                "ROUTE_HANDLER",
                "platform_fee_payment_unmatched",
                detail="A platform-fee payment arrived for an order no fee carries.",
                payment_id=payment.payment_id,
            )
            raise ProblemError.conflict(
                "platform_fee_unmatched",
                "This payment's order does not belong to a platform fee.",
                remediation="Nothing was recorded. Reconcile it against the provider dashboard.",
            )
        recorded = await record_payment(
            session,
            tenant_id=payment.tenant_id,
            charge=charge,
            amount_inr=payment.amount_inr,
            method="razorpay",
            payment_ref=payment.payment_id,
            paid_at=datetime.now(UTC),
        )
        if not recorded:
            settled_by = await paid_with(session, charge_id=charge.id)
            if settled_by is not None and settled_by != payment.payment_id.strip():
                # A second, different payment for a fee already paid (a bank transfer
                # recorded by an operator and an online payment, or two orders): real
                # money received that nothing records. It needs a refund by hand.
                alert(
                    "ROUTE_HANDLER",
                    "platform_fee_paid_twice",
                    detail=(
                        "a platform-fee payment arrived for a fee already settled by another "
                        "payment; it was not recorded and should be refunded"
                    ),
                    tenant_id=str(payment.tenant_id),
                    charge_id=str(charge.id),
                    payment_id=payment.payment_id,
                )
        if claim is not None:
            await mark_inbox_processed(session, row_id=claim.row_id)
    log.info(
        "platform_fee_paid",
        extra={"tenant_id": str(payment.tenant_id), "charge_id": str(charge.id)},
    )
    return EventResult(
        status="fee_paid" if recorded else "duplicate",
        payment_id=payment.payment_id,
        amount_inr=to_paise(payment.amount_inr),
    )


async def apply_payment_state(envelope: Any, *, event: str, failed: bool) -> EventResult:
    """`payment.authorized` / `payment.failed`: no money moves. The attempt row moves to
    `authorized` or `failed`; a failed auto-recharge debit is counted against the switch.
    Best-effort by design: an event we cannot place is acked, never retried for ever."""
    route = await route_for(payment_order_id(envelope))
    attempt = payment_attempt_ids(envelope, tenant_hint=None if route is None else route.tenant_id)
    if attempt is None:
        return EventResult(status="failed" if failed else "authorized")
    entity = _entity(envelope, "payment") or {}
    error_code = entity.get("error_code")
    async with tenant_session(attempt.tenant_id) as session:
        await settle_attempt(
            session,
            tenant_id=attempt.tenant_id,
            order_id=attempt.order_id,
            payment_id=attempt.payment_id,
            status="failed" if failed else "authorized",
        )
        if failed and route is not None and route.purpose == AUTO_RECHARGE:
            await settle_charge(
                session,
                tenant_id=attempt.tenant_id,
                order_id=attempt.order_id,
                payment_id=attempt.payment_id,
                captured=False,
                failure_code=error_code if isinstance(error_code, str) else None,
            )
    return EventResult(status="failed" if failed else "authorized", payment_id=attempt.payment_id)


async def _refund_of(envelope: Any) -> tuple[RefundEvent, bool]:
    """The refund in a refund event, and whether WE issued it (it carries our notes).

    A refund made from the Razorpay dashboard carries none of our notes, but the event also
    carries the refunded payment (`webhooks/refunds.md`, read 18 Dec 2026), so its tenant is
    the payment's: our order record first, then the payment's notes, as `apply_captured`
    resolves it. Without this a dashboard refund of a top-up left the credit on the wallet
    while the money went back to the client."""
    try:
        return extract_refund(envelope), True
    except ProblemError as exc:
        if exc.code != UNATTRIBUTED_CODE:
            raise
        route = await route_for(payment_order_id(envelope))
        hint = route.tenant_id if route is not None else _notes_tenant(_entity(envelope, "payment"))
        if hint is None:
            raise
        return extract_refund(envelope, tenant_hint=hint), False


def _refund_unattributed() -> ProblemError:
    return ProblemError.business_rule(
        UNATTRIBUTED_CODE,
        "This refund is of a payment that is not a top-up on the account it names.",
        remediation="Nothing was recorded. Reconcile it by hand: runbooks/topup-payments.md.",
    )


async def apply_refund_processed(
    envelope: Any, *, event: str, event_id: str | None, ip: str | None
) -> EventResult:
    """A processed refund → one COMPENSATING `credit_ledger` entry, deduped twice.

    A refund we did not issue debits a wallet only when that wallet holds the top-up of the
    refunded payment: a dashboard refund of a platform-fee payment, or of a payment that was
    never credited, moves no credit and is left to the reconciliation and its alarm."""
    refund, ours = await _refund_of(envelope)
    async with tenant_session(refund.tenant_id) as session:
        await _require_tenant(session, refund.tenant_id)
        if not ours and (
            await find_topup(session, tenant_id=refund.tenant_id, ref=refund.payment_id) is None
        ):
            raise _refund_unattributed()
        claim = await claim_inbox_event(
            session,
            provider=PROVIDER,
            event_key=event_id or f"{event}:{refund.refund_id}",
            payload_hash=body_hash(
                {
                    "refund_id": refund.refund_id,
                    "payment_id": refund.payment_id,
                    "tenant_id": str(refund.tenant_id),
                    "amount_inr": str(refund.amount_inr),
                    "currency": refund.currency,
                }
            ),
            event_name=event,
        )
        if claim.state == "duplicate":
            balance = await get_balance(session, tenant_id=refund.tenant_id)
            return EventResult(
                status="duplicate",
                payment_id=refund.payment_id,
                balance_inr=to_paise(balance.amount_inr),
            )
        result = await credit_refund(session, refund=refund, ip=ip)
        await mark_inbox_processed(session, row_id=claim.row_id)
    return EventResult(
        status="refunded" if result.recorded else "duplicate",
        payment_id=refund.payment_id,
        entry_id=result.entry_id,
        amount_inr=to_paise(refund.amount_inr),
        balance_inr=to_paise(result.balance.amount_inr),
    )


async def apply_refund_created(envelope: Any, *, event: str, event_id: str | None) -> EventResult:
    """A refund was created. One we asked for set its credit aside when it was claimed, so
    nothing happens. One made on the Razorpay dashboard of a top-up on this wallet has its
    credit set aside now (`refund_hold`), so it cannot be spent while the refund processes;
    `refund.processed` turns the hold into the refund and `refund.failed` gives it back."""
    refund, ours = await _refund_of(envelope)
    if ours:
        return EventResult(status="ignored", payment_id=refund.payment_id)
    async with tenant_session(refund.tenant_id) as session:
        await _require_tenant(session, refund.tenant_id)
        paid = await find_topup(session, tenant_id=refund.tenant_id, ref=refund.payment_id)
        if paid is None:
            # A refund of a platform-fee payment, or of a payment never credited, moves no
            # credit; `refund.processed` refuses it and the reconciliation alarms.
            return EventResult(status="ignored", payment_id=refund.payment_id)
        claim = await claim_inbox_event(
            session,
            provider=PROVIDER,
            event_key=event_id or f"{event}:{refund.refund_id}",
            payload_hash=body_hash(
                {
                    "refund_id": refund.refund_id,
                    "payment_id": refund.payment_id,
                    "tenant_id": str(refund.tenant_id),
                    "amount_inr": str(refund.amount_inr),
                    "currency": refund.currency,
                }
            ),
            event_name=event,
        )
        if claim.state == "duplicate":
            return EventResult(status="duplicate", payment_id=refund.payment_id)
        held = await hold_dashboard_refund(session, refund=refund, paid_entry_id=paid.entry_id)
        await mark_inbox_processed(session, row_id=claim.row_id)
        balance = await get_balance(session, tenant_id=refund.tenant_id)
    return EventResult(
        status="refund_held" if held else "duplicate",
        payment_id=refund.payment_id,
        amount_inr=to_paise(refund.amount_inr),
        balance_inr=to_paise(balance.amount_inr),
    )


async def apply_refund_failed(envelope: Any) -> EventResult:
    """A refund Razorpay could not process: no money left us, so the claim it held on the
    payment's refund ceiling is failed (the next attempt gets a new key) and the admin is
    told (`razorpay_refund_failed`). Only the claim this refund was bound to, so a late
    redelivery for an earlier attempt cannot fail the attempt that replaced it."""
    refund, ours = await _refund_of(envelope)
    async with tenant_session(refund.tenant_id) as session:
        await _require_tenant(session, refund.tenant_id)
        key = await claim_of_failed_refund(
            session, tenant_id=refund.tenant_id, refund=refund, issued_by_us=ours
        )
        if key is not None:
            await release_refund_claim(
                session, tenant_id=refund.tenant_id, refund_key=key, refund_id=refund.refund_id
            )
        elif not ours:
            await release_dashboard_refund_hold(session, refund=refund)
        await write_audit(
            session,
            action="refund.failed",
            actor_type="system",
            tenant_id=refund.tenant_id,
            object_type="credit_ledger",
            object_id=refund.refund_id,
            summary={
                "refund_ref": refund.refund_id,
                "payment_ref": refund.payment_id,
                "amount_inr": str(to_paise(refund.amount_inr)),
            },
        )
    alert(
        "ROUTE_HANDLER",
        "razorpay_refund_failed",
        detail="A refund could not be processed by Razorpay. Nothing left the client's wallet; "
        "issue it again or pay it by bank transfer.",
        tenant_id=str(refund.tenant_id),
        refund_id=refund.refund_id,
    )
    return EventResult(status="refund_failed", payment_id=refund.payment_id)


async def apply_token(envelope: Any, *, event: str) -> EventResult:
    """`token.confirmed|rejected|cancelled|paused` → the mandate's state. A token we do not
    know yet (its route is written when the authorisation payment or the browser's return
    reaches us) is acked; the mandate sweep reads its state from Razorpay instead."""
    entity = _entity(envelope, "token")
    token_id = entity.get("id") if entity else None
    status = token_status_of_event(event)
    if not isinstance(token_id, str) or status is None:
        return EventResult(status="ignored")
    route = await route_for(token_id)
    if route is None:
        log.info("razorpay_token_unrouted", extra={"event": event})
        return EventResult(status="ignored")
    async with tenant_session(route.tenant_id) as session:
        await apply_token_status(
            session, tenant_id=route.tenant_id, token_id=token_id, status=status
        )
    return EventResult(status="mandate")


async def apply_dispute(envelope: Any, *, event: str, event_id: str | None) -> EventResult:
    """A `payment.dispute.*` event: tenant from OUR order record, else the disputed
    payment's notes, then `disputes.apply_dispute_event`.

    Our record wins over the notes because Checkout options are set in the payer's browser,
    so a payment's notes can name any account. `apply_captured` refuses such a payment
    (`verify_order`); trusting the notes here would let the payer's chargeback pause another
    account's outbound calling and debit its wallet."""
    dispute = extract_dispute(envelope)
    route = await route_for(payment_order_id(envelope))
    notes_tenant = _notes_tenant(_entity(envelope, "payment"))
    if route is not None:
        if notes_tenant is not None and notes_tenant != route.tenant_id:
            log.error(
                "razorpay_dispute_tenant_mismatch",
                extra={"dispute_id": dispute.dispute_id, "order_id": route.object_id},
            )
        tenant_id: UUID | None = route.tenant_id
    else:
        tenant_id = notes_tenant
    if tenant_id is None:
        raise _unknown_tenant()
    async with tenant_session(tenant_id) as session:
        await _require_tenant(session, tenant_id)
        claim = await claim_inbox_event(
            session,
            provider=PROVIDER,
            event_key=event_id or f"{event}:{dispute.dispute_id}",
            payload_hash=body_hash(
                {"dispute_id": dispute.dispute_id, "status": dispute.status, "event": event}
            ),
            event_name=event,
        )
        if claim.state == "duplicate":
            return EventResult(status="duplicate", payment_id=dispute.payment_id)
        await apply_dispute_event(session, tenant_id=tenant_id, event=event, dispute=dispute)
        await mark_inbox_processed(session, row_id=claim.row_id)
    return EventResult(status="dispute", payment_id=dispute.payment_id)


__all__ = [
    "EventResult",
    "EventStatus",
    "apply_captured",
    "apply_dispute",
    "apply_payment_state",
    "apply_refund_created",
    "apply_refund_failed",
    "apply_refund_processed",
    "apply_token",
]
