"""A refund made on the Razorpay dashboard carries none of our notes. Its tenant is the refunded
payment's, which the refund event carries beside the refund (`payload.payment.entity`,
https://razorpay.com/docs/webhooks/refunds/, read 18 Dec 2026), so the wallet that took the
top-up gives the credit back, exactly once, and no other wallet is touched."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from apps.api.billing import payments
from apps.api.billing.payment_objects import record_route
from apps.api.billing.razorpay_api import ProviderPayment, ProviderRefundRow
from apps.api.db.session import tenant_session
from tests.razorpay_events_test import (  # noqa: F401 (autouse fixture)
    _client,
    _configured,
    _fund,
    _ledger,
    _payment_id,
    _refund_id,
    _sign,
    _tenant,
)
from tests.razorpay_payments_e2e_test import FakeApi

pytestmark = [pytest.mark.rls]


def _dashboard_refund(
    *,
    refund_id: str,
    payment_id: str,
    order_id: str | None,
    payment_notes: Any,
    amount: int = 100000,
    event: str = "refund.processed",
) -> dict[str, Any]:
    """The documented shape: refund notes are ours only when we issued the refund; the
    payment's notes are `[]` when empty."""
    refund = {
        "id": refund_id,
        "payment_id": payment_id,
        "amount": amount,
        "currency": "INR",
        "status": "processed" if event == "refund.processed" else "failed",
        "notes": {"comment": "refunded from the dashboard"},
    }
    payment = {
        "id": payment_id,
        "order_id": order_id,
        "amount": 250000,
        "currency": "INR",
        "status": "refunded",
        "notes": payment_notes,
    }
    return {
        "event": event,
        "payload": {"refund": {"entity": refund}, "payment": {"entity": payment}},
    }


async def _order_of(tenant_id: UUID, purpose: str = "topup") -> str:
    order_id = _payment_id("order").replace("pay_", "order_")
    async with tenant_session(tenant_id) as session:
        await record_route(
            session,
            tenant_id=tenant_id,
            object_id=order_id,
            kind="order",
            purpose=purpose,  # type: ignore[arg-type]
            amount_inr=Decimal("2500.00"),
        )
    return order_id


async def _post(envelope: dict[str, Any]) -> dict[str, Any]:
    raw, headers = _sign(envelope)
    async with _client() as http:
        response = await http.post("/hooks/v1/razorpay", content=raw, headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_a_dashboard_refund_of_our_order_takes_the_credit_back_once() -> None:
    tenant_id = await _tenant()
    pid = _payment_id("DASH")
    await _fund(tenant_id, payment_id=pid, amount_inr="2500.00")
    envelope = _dashboard_refund(
        refund_id=_refund_id("DASH"),
        payment_id=pid,
        order_id=await _order_of(tenant_id),
        payment_notes=[],
    )

    first = await _post(envelope)
    replay = await _post(envelope)

    assert first["status"] == "refunded"
    assert first["balance_inr"] == "1500.00"
    assert replay["status"] == "duplicate"
    refunds = [row for row in await _ledger(tenant_id) if row[0] == "refund"]
    assert [row[1] for row in refunds] == [Decimal("-1000.0000")]


async def test_a_dashboard_refund_without_our_order_uses_the_payments_notes() -> None:
    tenant_id = await _tenant()
    pid = _payment_id("DASHN")
    await _fund(tenant_id, payment_id=pid, amount_inr="2500.00")
    body = await _post(
        _dashboard_refund(
            refund_id=_refund_id("DASHN"),
            payment_id=pid,
            order_id=None,
            payment_notes={payments.NOTES_TENANT_KEY: str(tenant_id)},
        )
    )
    assert body["status"] == "refunded"
    assert body["balance_inr"] == "1500.00"


async def test_a_dashboard_refund_of_a_payment_this_wallet_never_took_moves_nothing() -> None:
    """A platform-fee payment, or a payment whose notes name an account it was never credited
    to, is not a top-up on that wallet: nothing is debited, and the event is acknowledged."""
    tenant_id = await _tenant()
    await _fund(tenant_id, payment_id=_payment_id("OTHER"), amount_inr="2500.00")
    body = await _post(
        _dashboard_refund(
            refund_id=_refund_id("FEE"),
            payment_id=_payment_id("FEE"),
            order_id=await _order_of(tenant_id, purpose="platform_fee"),
            payment_notes=[],
        )
    )
    assert body["status"] == "unattributed"
    assert [row for row in await _ledger(tenant_id) if row[0] == "refund"] == []


async def test_a_failed_dashboard_refund_is_placed_and_moves_nothing() -> None:
    tenant_id = await _tenant()
    pid = _payment_id("DFAIL")
    await _fund(tenant_id, payment_id=pid, amount_inr="2500.00")
    body = await _post(
        _dashboard_refund(
            refund_id=_refund_id("DFAIL"),
            payment_id=pid,
            order_id=await _order_of(tenant_id),
            payment_notes=[],
            event="refund.failed",
        )
    )
    assert body["status"] == "refund_failed"
    assert [row for row in await _ledger(tenant_id) if row[0] == "refund"] == []


@dataclass
class _FetchingApi(FakeApi):
    fetchable: list[ProviderPayment] = field(default_factory=list)

    async def fetch_payment(self, payment_id: str) -> ProviderPayment:
        return next(p for p in self.fetchable if p.payment_id == payment_id)


async def test_reconciliation_places_a_dashboard_refund_of_a_payment_older_than_its_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The payment is not in the window's listing (refunds come days after the payment), so
    reconciliation reads it by id rather than calling the refund unexplained for ever."""
    from apps.api.billing import reconciliation

    tenant_id = await _tenant()
    pid = _payment_id("OLD")
    await _fund(tenant_id, payment_id=pid, amount_inr="2500.00")
    rid = _refund_id("OLD")
    fake = _FetchingApi(
        refunds=[
            ProviderRefundRow(
                refund_id=rid,
                payment_id=pid,
                amount_paise=100000,
                currency="INR",
                status="processed",
                notes={},
            )
        ],
        fetchable=[
            ProviderPayment(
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
        ],
    )
    monkeypatch.setattr(reconciliation, "razorpay_api", lambda: fake)
    monkeypatch.setattr(reconciliation, "alert", lambda *a, **k: None)

    report = await reconciliation.reconcile()

    assert report.refunds_recorded_late == [rid]
    assert report.unexplained == []
    refunds = [row for row in await _ledger(tenant_id) if row[0] == "refund"]
    assert [(row[1], row[2]) for row in refunds] == [(Decimal("-1000.0000"), rid)]


# --- the client's "refund on its way" list --------------------------------------------------


async def test_a_refund_in_flight_is_listed_until_it_processes_or_fails() -> None:
    import uuid

    from apps.api.billing.wallet_routes import read_refunds_in_flight
    from apps.api.core.context import Principal

    tenant_id = await _tenant()
    principal = Principal(
        realm="client", user_id=uuid.uuid4(), tenant_id=tenant_id, role="owner", impersonating=False
    )
    pid = _payment_id("FLIGHT")
    await _fund(tenant_id, payment_id=pid, amount_inr="2500.00")
    claims = []
    for amount in ("400.00", "300.00"):
        async with tenant_session(tenant_id) as session:
            entry = await payments.find_topup(session, tenant_id=tenant_id, ref=pid)
            assert entry is not None
            claims.append(
                await payments.claim_refund(
                    session,
                    tenant_id=tenant_id,
                    payment_id=pid,
                    amount_inr=Decimal(amount),
                    payment_total_inr=Decimal("2500.00"),
                    topup_entry_id=entry.entry_id,
                )
            )

    listed = await read_refunds_in_flight(principal)
    assert sorted(r.amount_inr for r in listed) == [Decimal("300.00"), Decimal("400.00")]
    assert {r.reaches_you_within_working_days for r in listed} == {payments.REFUND_PROCESSING_DAYS}

    rid = _refund_id("FLIGHT")
    async with tenant_session(tenant_id) as session:
        await payments.bind_refund_claim(
            session, tenant_id=tenant_id, refund_key=claims[0].refund_key, refund_id=rid
        )
        await payments.credit_refund(
            session,
            refund=payments.RefundEvent(
                refund_id=rid,
                payment_id=pid,
                tenant_id=tenant_id,
                amount_inr=Decimal("400.00"),
                currency="INR",
            ),
        )
        await payments.release_refund_claim(
            session, tenant_id=tenant_id, refund_key=claims[1].refund_key
        )

    assert await read_refunds_in_flight(principal) == []
