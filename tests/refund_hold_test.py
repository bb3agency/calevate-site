"""A refund's credit is set aside the moment the refund is asked for (`billing/refund_hold`).

Razorpay processes a normal refund in 5-7 working days (razorpay.com/docs/payments/refunds,
read 18 Dec 2026). The credit used to stay spendable until `refund.processed`, so a client
could call on credit that was already being paid back to them. These tests pin: the credit
is unspendable from the request on, a processed refund debits it exactly once, a failed one
gives it back, and redelivered or out-of-order events change nothing further."""

from __future__ import annotations

import copy
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
import pytest
from apps.api.billing import payments
from apps.api.billing.payment_routes import RefundIn
from apps.api.billing.razorpay_api import ProviderPayment, ProviderRefundRow
from apps.api.billing.service import get_balance, record_entry
from apps.api.compliance.service import credits_exhausted
from apps.api.core.errors import ProblemError
from apps.api.db.session import tenant_session
from sqlalchemy import text
from tests.razorpay_dashboard_refund_test import _dashboard_refund, _order_of, _post
from tests.razorpay_events_test import (  # noqa: F401 (autouse fixture)
    _admin,
    _configured,
    _fund,
    _install_refund,
    _payment_id,
    _refund_envelope,
    _refund_id,
    _refund_ok,
    _request,
    _tenant,
    issue_tenant_refund,
)
from tests.razorpay_payments_e2e_test import FakeApi

pytestmark = [pytest.mark.rls]


async def _balance(tenant_id: UUID) -> Decimal:
    async with tenant_session(tenant_id) as session:
        return (await get_balance(session, tenant_id=tenant_id)).amount_inr


async def _lots_total(tenant_id: UUID) -> Decimal:
    async with tenant_session(tenant_id) as session:
        total = (
            await session.execute(
                text(
                    "SELECT COALESCE(SUM(credits_remaining), 0) FROM credit_lots "
                    "WHERE tenant_id = :t AND closed_at IS NULL"
                ),
                {"t": tenant_id},
            )
        ).scalar()
    return Decimal(str(total))


async def _assert_wallet(tenant_id: UUID, expected: str) -> None:
    """The balance, and the lots it is spent from, both at `expected` (invariant §2.3.1)."""
    assert await _balance(tenant_id) == Decimal(expected)
    assert await _lots_total(tenant_id) == Decimal(expected)


async def _refund_rows(tenant_id: UUID) -> list[Decimal]:
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text("SELECT delta FROM credit_ledger WHERE tenant_id = :t AND reason = 'refund'"),
                {"t": tenant_id},
            )
        ).all()
    return [Decimal(str(r[0])) for r in rows]


async def _pending_refund(
    monkeypatch: pytest.MonkeyPatch, *, tag: str, amount: str | None = "1000.00"
) -> tuple[UUID, str, str]:
    """A ₹2,500 top-up and an operator refund the provider accepted and has not processed."""
    tenant_id = await _tenant()
    pid = _payment_id(tag)
    rid = _refund_id(tag)
    await _fund(tenant_id, payment_id=pid, amount_inr="2500.00")
    _install_refund(monkeypatch, _refund_ok(refund_id=rid, status="pending"))
    out = await issue_tenant_refund(
        tenant_id,
        RefundIn(
            payment_id=pid,
            amount_inr=None if amount is None else Decimal(amount),
            reason="client asked",
        ),
        _request(),
        _admin(),
    )
    assert out.recorded is False
    assert out.set_aside_inr == Decimal(amount or "2500.00")
    return tenant_id, pid, rid


def _ours(event: str, *, refund_id: str, payment_id: str, tenant_id: UUID) -> dict[str, Any]:
    envelope = _refund_envelope(
        refund_id=refund_id, payment_id=payment_id, tenant_id=tenant_id, amount=100000
    )
    envelope["event"] = event
    envelope["payload"]["refund"]["entity"]["status"] = event.split(".")[1]
    return envelope


# --- the credit is unspendable from the request on ----------------------------------------


async def test_a_refund_in_flight_is_off_the_balance_and_the_lots_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, _pid, _rid = await _pending_refund(monkeypatch, tag="HOLD")
    await _assert_wallet(tenant_id, "1500.00")
    assert await _refund_rows(tenant_id) == []


async def test_spending_the_refunded_credit_is_refused_while_the_refund_is_on_its_way(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The whole payment is being refunded: the outbound gate stops, and a debit that may
    not overdraw is refused rather than spending the money going back."""
    tenant_id, _pid, _rid = await _pending_refund(monkeypatch, tag="SPEND", amount=None)
    async with tenant_session(tenant_id) as session:
        assert await credits_exhausted(session, tenant_id=tenant_id) is True
        with pytest.raises(ProblemError) as refused:
            await record_entry(
                session, tenant_id=tenant_id, delta=Decimal("-100.00"), reason="usage"
            )
    assert refused.value.code == "insufficient_credits"


async def test_a_second_refund_cannot_take_the_credit_already_set_aside(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The set-aside is off the lot, so the unspent ceiling is not subtracted twice: ₹1,500
    is still refundable, and not ₹500."""
    tenant_id, pid, _rid = await _pending_refund(monkeypatch, tag="CEIL")
    async with tenant_session(tenant_id) as session:
        entry = await payments.find_topup(session, tenant_id=tenant_id, ref=pid)
        assert entry is not None
        refundable = await payments.refundable_of_payment(
            session,
            tenant_id=tenant_id,
            payment_id=pid,
            payment_total_inr=Decimal("2500.00"),
            topup_entry_id=entry.entry_id,
        )
    assert refundable == Decimal("1500.00")


# --- processed: the set-aside becomes the refund, exactly once -----------------------------


async def test_processed_debits_once_and_a_redelivery_changes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, pid, rid = await _pending_refund(monkeypatch, tag="PROC")
    envelope = _ours("refund.processed", refund_id=rid, payment_id=pid, tenant_id=tenant_id)

    first = await _post(envelope)
    again = await _post(copy.deepcopy(envelope))

    assert first["status"] == "refunded"
    assert first["balance_inr"] == "1500.00"
    assert again["status"] == "duplicate"
    await _assert_wallet(tenant_id, "1500.00")
    assert await _refund_rows(tenant_id) == [Decimal("-1000.0000")]


async def test_processed_before_the_console_heard_the_answer_still_settles_the_hold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The claim is committed before the provider is called, so `refund.processed` can only
    outrun the binding of the refund id, never the claim: it binds the claim and settles."""
    tenant_id = await _tenant()
    pid, rid = _payment_id("EARLY"), _refund_id("EARLY")
    await _fund(tenant_id, payment_id=pid, amount_inr="2500.00")
    async with tenant_session(tenant_id) as session:
        entry = await payments.find_topup(session, tenant_id=tenant_id, ref=pid)
        assert entry is not None
        await payments.claim_refund(
            session,
            tenant_id=tenant_id,
            payment_id=pid,
            amount_inr=Decimal("1000.00"),
            payment_total_inr=Decimal("2500.00"),
            topup_entry_id=entry.entry_id,
        )
    await _assert_wallet(tenant_id, "1500.00")

    await _post(_ours("refund.processed", refund_id=rid, payment_id=pid, tenant_id=tenant_id))

    await _assert_wallet(tenant_id, "1500.00")
    assert await _refund_rows(tenant_id) == [Decimal("-1000.0000")]


async def test_a_stale_failure_after_processed_gives_nothing_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Processed is a refund's final state, so a failure delivered after it is stale."""
    tenant_id, pid, rid = await _pending_refund(monkeypatch, tag="STALE")
    await _post(_ours("refund.processed", refund_id=rid, payment_id=pid, tenant_id=tenant_id))
    await _post(_ours("refund.failed", refund_id=rid, payment_id=pid, tenant_id=tenant_id))

    await _assert_wallet(tenant_id, "1500.00")
    async with tenant_session(tenant_id) as session:
        failed = (
            await session.execute(
                text("SELECT failed_at FROM refund_intents WHERE refund_ref = :r"), {"r": rid}
            )
        ).scalar()
    assert failed is None


# --- failed: the set-aside comes back --------------------------------------------------------


async def test_a_failed_refund_gives_the_credit_back_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, pid, rid = await _pending_refund(monkeypatch, tag="FAIL")
    envelope = _ours("refund.failed", refund_id=rid, payment_id=pid, tenant_id=tenant_id)

    await _post(envelope)
    await _post(copy.deepcopy(envelope))

    await _assert_wallet(tenant_id, "2500.00")
    assert await _refund_rows(tenant_id) == []


async def test_a_processed_delivery_after_a_failed_one_debits_exactly_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, pid, rid = await _pending_refund(monkeypatch, tag="FTHENP")
    await _post(_ours("refund.failed", refund_id=rid, payment_id=pid, tenant_id=tenant_id))
    await _post(_ours("refund.processed", refund_id=rid, payment_id=pid, tenant_id=tenant_id))

    await _assert_wallet(tenant_id, "1500.00")
    assert await _refund_rows(tenant_id) == [Decimal("-1000.0000")]


async def test_a_refund_the_provider_refuses_gives_the_set_aside_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = await _tenant()
    pid = _payment_id("REFUSE")
    await _fund(tenant_id, payment_id=pid, amount_inr="2500.00")
    _install_refund(monkeypatch, lambda _r: httpx.Response(400, json={}))

    with pytest.raises(ProblemError) as refused:
        await issue_tenant_refund(
            tenant_id,
            RefundIn(payment_id=pid, amount_inr=Decimal("1000.00"), reason="x"),
            _request(),
            _admin(),
        )

    assert refused.value.code == payments.REFUND_REJECTED_CODE
    await _assert_wallet(tenant_id, "2500.00")


# --- a refund made on the Razorpay dashboard ----------------------------------------------


def _dashboard(event: str, *, refund_id: str, payment_id: str, order_id: str) -> dict[str, Any]:
    envelope = _dashboard_refund(
        refund_id=refund_id, payment_id=payment_id, order_id=order_id, payment_notes=[]
    )
    envelope["event"] = event
    envelope["payload"]["refund"]["entity"]["status"] = {
        "refund.created": "pending",
        "refund.processed": "processed",
        "refund.failed": "failed",
    }[event]
    return envelope


async def _dashboard_tenant(tag: str) -> tuple[UUID, str, str, str]:
    tenant_id = await _tenant()
    pid, rid = _payment_id(tag), _refund_id(tag)
    await _fund(tenant_id, payment_id=pid, amount_inr="2500.00")
    return tenant_id, pid, rid, await _order_of(tenant_id)


async def test_a_dashboard_refund_is_set_aside_when_created_and_settled_once() -> None:
    tenant_id, pid, rid, order = await _dashboard_tenant("DCRE")
    created = _dashboard("refund.created", refund_id=rid, payment_id=pid, order_id=order)

    first = await _post(created)
    replay = await _post(copy.deepcopy(created))
    await _assert_wallet(tenant_id, "1500.00")
    processed = await _post(
        _dashboard("refund.processed", refund_id=rid, payment_id=pid, order_id=order)
    )

    assert first["status"] == "refund_held"
    assert replay["status"] == "duplicate"
    assert processed["balance_inr"] == "1500.00"
    await _assert_wallet(tenant_id, "1500.00")
    assert await _refund_rows(tenant_id) == [Decimal("-1000.0000")]


async def test_a_failed_dashboard_refund_gives_its_set_aside_back() -> None:
    tenant_id, pid, rid, order = await _dashboard_tenant("DFL")
    await _post(_dashboard("refund.created", refund_id=rid, payment_id=pid, order_id=order))
    await _post(_dashboard("refund.failed", refund_id=rid, payment_id=pid, order_id=order))
    await _assert_wallet(tenant_id, "2500.00")


async def test_a_created_event_after_the_refund_failed_sets_nothing_aside() -> None:
    tenant_id, pid, rid, order = await _dashboard_tenant("DLATE")
    await _post(_dashboard("refund.failed", refund_id=rid, payment_id=pid, order_id=order))
    late = await _post(_dashboard("refund.created", refund_id=rid, payment_id=pid, order_id=order))
    assert late["status"] == "duplicate"
    await _assert_wallet(tenant_id, "2500.00")


async def test_a_created_event_after_the_refund_processed_sets_nothing_aside() -> None:
    tenant_id, pid, rid, order = await _dashboard_tenant("DPFIRST")
    await _post(_dashboard("refund.processed", refund_id=rid, payment_id=pid, order_id=order))
    await _post(_dashboard("refund.created", refund_id=rid, payment_id=pid, order_id=order))
    await _assert_wallet(tenant_id, "1500.00")
    assert await _refund_rows(tenant_id) == [Decimal("-1000.0000")]


async def test_our_own_created_event_sets_nothing_aside_a_second_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, pid, rid = await _pending_refund(monkeypatch, tag="OWNC")
    body = await _post(_ours("refund.created", refund_id=rid, payment_id=pid, tenant_id=tenant_id))
    assert body["status"] == "ignored"
    await _assert_wallet(tenant_id, "1500.00")


# --- the daily reconciliation ----------------------------------------------------------------


def _row(rid: str, pid: str, status: str, notes: dict[str, str]) -> ProviderRefundRow:
    return ProviderRefundRow(
        refund_id=rid,
        payment_id=pid,
        amount_paise=100000,
        currency="INR",
        status=status,
        notes=notes,
    )


async def test_reconciliation_settles_a_held_refund_whose_webhook_never_came(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.api.billing import reconciliation

    tenant_id, pid, rid = await _pending_refund(monkeypatch, tag="RECON")
    notes = {payments.NOTES_TENANT_KEY: str(tenant_id)}
    fake = FakeApi(refunds=[_row(rid, pid, "processed", notes)])
    monkeypatch.setattr(reconciliation, "razorpay_api", lambda: fake)
    monkeypatch.setattr(reconciliation, "alert", lambda *a, **k: None)

    report = await reconciliation.reconcile()
    again = await reconciliation.reconcile()

    assert report.refunds_recorded_late == [rid]
    assert again.refunds_recorded_late == []
    await _assert_wallet(tenant_id, "1500.00")
    assert await _refund_rows(tenant_id) == [Decimal("-1000.0000")]


async def test_reconciliation_sets_aside_a_pending_dashboard_refund(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.api.billing import reconciliation

    tenant_id, pid, rid, _order = await _dashboard_tenant("RPEND")
    paid = ProviderPayment(
        payment_id=pid,
        status="refunded",
        amount_paise=250000,
        currency="INR",
        order_id=None,
        method="upi",
        international=False,
        token_id=None,
        customer_id=None,
        notes={payments.NOTES_TENANT_KEY: str(tenant_id)},
        error_code=None,
        created_at=0,
        captured=True,
    )
    fake = FakeApi(payments=[paid], refunds=[_row(rid, pid, "pending", {})])
    monkeypatch.setattr(reconciliation, "razorpay_api", lambda: fake)
    monkeypatch.setattr(reconciliation, "alert", lambda *a, **k: None)

    report = await reconciliation.reconcile()
    await reconciliation.reconcile()

    assert report.refunds_held_late == [rid]
    await _assert_wallet(tenant_id, "1500.00")


# --- what the client sees ----------------------------------------------------------------------


async def test_the_client_sees_the_refund_set_aside_and_the_rows_labelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import uuid

    from apps.api.billing.wallet_routes import read_refunds_in_flight, read_wallet_ledger
    from apps.api.core.context import Principal

    tenant_id, pid, rid = await _pending_refund(monkeypatch, tag="SEEN")
    principal = Principal(
        realm="client", user_id=uuid.uuid4(), tenant_id=tenant_id, role="owner", impersonating=False
    )

    listed = await read_refunds_in_flight(principal)
    assert [(r.amount_inr, r.set_aside) for r in listed] == [(Decimal("1000.00"), True)]

    await _post(_ours("refund.processed", refund_id=rid, payment_id=pid, tenant_id=tenant_id))
    assert await read_refunds_in_flight(principal) == []
    labels = [e.label for e in (await read_wallet_ledger(principal)).entries]
    assert "Set aside for your refund" in labels
    assert "Set-aside amount used for your refund" in labels


async def test_a_dashboard_refund_in_flight_is_listed_as_set_aside() -> None:
    import uuid

    from apps.api.billing.wallet_routes import read_refunds_in_flight
    from apps.api.core.context import Principal

    tenant_id, pid, rid, order = await _dashboard_tenant("DLIST")
    await _post(_dashboard("refund.created", refund_id=rid, payment_id=pid, order_id=order))
    principal = Principal(
        realm="client", user_id=uuid.uuid4(), tenant_id=tenant_id, role="owner", impersonating=False
    )
    listed = await read_refunds_in_flight(principal)
    assert [(r.amount_inr, r.set_aside) for r in listed] == [(Decimal("1000.00"), True)]


async def test_the_spend_summary_counts_the_refund_once_and_never_as_a_correction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from apps.api.billing.wallet import read_runway

    tenant_id, pid, rid = await _pending_refund(monkeypatch, tag="SUMS")
    await _post(_ours("refund.processed", refund_id=rid, payment_id=pid, tenant_id=tenant_id))
    async with tenant_session(tenant_id) as session:
        balance = await get_balance(session, tenant_id=tenant_id)
        _runway, drawdown = await read_runway(session, tenant_id=tenant_id, balance=balance)

    assert drawdown.refunded_inr == Decimal("1000.00")
    assert drawdown.adjustments_inr == Decimal("0")
    assert drawdown.added_inr == Decimal("2500.00")
