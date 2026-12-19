"""Credit set aside for a refund that has been asked for and has not processed yet.

Razorpay takes 5-7 working days to process a normal refund
(razorpay.com/docs/payments/refunds, read 18 Dec 2026), and the refund's debit lands only
when `refund.processed` arrives. Checking the unspent credit when the refund is asked for
and debiting it a week later left that credit spendable in between: the client could
call on it and then be refunded money for calls they made. So the credit is held the
moment the refund is asked for, the same way a disputed payment is (`credit_hold`):

- asked for (`payments.claim_refund`), or a refund made on the Razorpay dashboard that
  `refund.created` or the daily reconciliation tells us about: a hold, `refund_hold:<key>`;
- processed (`payments.credit_refund`): the hold becomes the refund. A `settled` row
  gives the hold back without touching the lots and the `refund` row takes it again, so
  the money leaves the balance once and the lots once, at hold time;
- failed: a `released` row gives the credit back onto the lots it came from.

Settling and releasing share one ledger ref, `refund_hold_release:<key>`, so the unique
index on `(tenant_id, reason, ref)` lets only one of them ever be written. A failure seen
before any hold writes a zero `released` marker under that ref, so a late `refund.created`
cannot hold credit for a refund that already failed.

`<key>` is `claim:<refund key>` for a refund we asked for (the claim exists before the
provider answers, so the hold can be written under the same lock as the ceiling check),
and `refund:<refund id>` for one made on the dashboard, which has no claim.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.credit_hold import hold_credit, release_credit_hold
from apps.api.billing.service import find_entry_by_ref, record_entry, to_paise

REFUND_HOLD_KIND: Final = "refund_hold"
#: The hold given back because the refund processed and the `refund` row took it again.
REFUND_HOLD_SETTLED_KIND: Final = "refund_hold_settled"
#: The hold given back because the refund failed.
REFUND_HOLD_RELEASED_KIND: Final = "refund_hold_released"
#: The rows of a refund's set-aside: the hold, and the row that settles or releases it.
#: Money readers count these with refunds, never as an operator correction or as credit
#: added (`wallet.DRAWDOWN_BUCKETS_SQL`).
REFUND_HOLD_ROW_SQL: Final = (
    "reason = 'adjustment' AND COALESCE(meta->>'kind', '') IN "
    f"('{REFUND_HOLD_KIND}', '{REFUND_HOLD_SETTLED_KIND}', '{REFUND_HOLD_RELEASED_KIND}')"
)

#: The client's history labels for the three rows.
REFUND_HOLD_LABEL: Final = "Set aside for your refund"
REFUND_HOLD_SETTLED_LABEL: Final = "Set-aside amount used for your refund"
REFUND_HOLD_RELEASED_LABEL: Final = "Refund did not go through, credit back"

_HOLD_PREFIX: Final = f"{REFUND_HOLD_KIND}:"
_CLAIM_KEY_PREFIX: Final = "claim:"
#: `hold_ref(claim_hold_key(""))` as a literal, for SQL that appends the refund key.
CLAIM_HOLD_REF_PREFIX: Final = f"{_HOLD_PREFIX}{_CLAIM_KEY_PREFIX}"
_RELEASE_PREFIX: Final = "refund_hold_release:"

#: Holds of a tenant not yet settled or released, newest first. The release row's ref is
#: the hold's key under `_RELEASE_PREFIX`, read from the hold's own `meta.hold_key`.
OPEN_HOLDS_SQL: Final = (
    "SELECT -h.delta AS amount, h.occurred_at, h.meta->>'hold_key' AS hold_key "
    "FROM credit_ledger h WHERE h.tenant_id = :tid AND h.reason = 'adjustment' "
    f"AND h.meta->>'kind' = '{REFUND_HOLD_KIND}' "
    "AND NOT EXISTS (SELECT 1 FROM credit_ledger r WHERE r.tenant_id = :tid "
    f"AND r.reason = 'adjustment' AND r.ref = '{_RELEASE_PREFIX}' || (h.meta->>'hold_key'))"
)


def claim_hold_key(refund_key: str) -> str:
    return f"{_CLAIM_KEY_PREFIX}{refund_key}"


def dashboard_hold_key(refund_id: str) -> str:
    return f"refund:{refund_id}"


def hold_ref(key: str) -> str:
    return f"{_HOLD_PREFIX}{key}"


def _release_ref(key: str) -> str:
    return f"{_RELEASE_PREFIX}{key}"


@dataclass(frozen=True, slots=True)
class OpenRefundHold:
    entry_id: UUID
    amount_inr: Decimal
    #: The hold row's `meta.lots`, which the `refund` row that settles it carries.
    lots: list[dict[str, Any]] | None
    #: The part of the hold no lot could cover.
    overdraft_inr: Decimal


async def open_refund_hold(
    session: AsyncSession, *, tenant_id: UUID, key: str
) -> OpenRefundHold | None:
    """The hold under `key` if it is neither settled nor released. Takes the credit lock."""
    hold = await find_entry_by_ref(
        session, tenant_id=tenant_id, reason="adjustment", ref=hold_ref(key)
    )
    if hold is None:
        return None
    if await find_entry_by_ref(
        session, tenant_id=tenant_id, reason="adjustment", ref=_release_ref(key)
    ):
        return None
    lots = (
        await session.execute(
            text("SELECT meta->'lots' FROM credit_ledger WHERE id = :id"), {"id": hold.entry_id}
        )
    ).scalar()
    splits = lots if isinstance(lots, list) else None
    overdraft = sum(
        (Decimal(str(s["credits"])) for s in splits or [] if s.get("lot_id") is None),
        Decimal("0"),
    )
    return OpenRefundHold(
        entry_id=hold.entry_id,
        amount_inr=abs(hold.amount_inr),
        lots=splits,
        overdraft_inr=to_paise(overdraft),
    )


async def hold_refund(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    key: str,
    amount_inr: Decimal,
    payment_id: str,
    paid_entry_id: UUID | None,
    source: str,
) -> bool:
    """Set the refund's credit aside, once. False when it is already held, or already
    settled or released (a late `refund.created` after the refund's outcome)."""
    if await find_entry_by_ref(
        session, tenant_id=tenant_id, reason="adjustment", ref=hold_ref(key)
    ) or await find_entry_by_ref(
        session, tenant_id=tenant_id, reason="adjustment", ref=_release_ref(key)
    ):
        return False
    await hold_credit(
        session,
        tenant_id=tenant_id,
        amount_inr=amount_inr,
        ref=hold_ref(key),
        paid_entry_id=paid_entry_id,
        meta={
            "kind": REFUND_HOLD_KIND,
            "source": source,
            "payment_ref": payment_id,
            "hold_key": key,
        },
    )
    return True


async def release_refund_hold(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    key: str,
    payment_id: str,
    source: str,
    mark_unheld: bool = False,
) -> bool:
    """The refund failed: give the held credit back. True when credit went back.

    `mark_unheld` is for a dashboard refund, whose `refund.created` may still be on its
    way: with no hold yet, a zero marker under the release ref stops that late event from
    holding credit for a refund that already failed. A claim is always held before its
    refund exists, so a claim with no hold (made before refunds were held) needs none."""
    hold = await open_refund_hold(session, tenant_id=tenant_id, key=key)
    meta = {
        "kind": REFUND_HOLD_RELEASED_KIND,
        "source": source,
        "payment_ref": payment_id,
        "hold_key": key,
    }
    if hold is None:
        if (
            not mark_unheld
            or await find_entry_by_ref(
                session, tenant_id=tenant_id, reason="adjustment", ref=hold_ref(key)
            )
            or await find_entry_by_ref(
                session, tenant_id=tenant_id, reason="adjustment", ref=_release_ref(key)
            )
        ):
            return False
        await record_entry(
            session,
            tenant_id=tenant_id,
            delta=Decimal("0"),
            reason="adjustment",
            ref=_release_ref(key),
            meta=meta,
            allow_zero=True,
        )
        return False
    await release_credit_hold(
        session,
        tenant_id=tenant_id,
        hold_entry_id=hold.entry_id,
        hold_amount_inr=hold.amount_inr,
        ref=_release_ref(key),
        meta=meta,
        payment_id=payment_id,
    )
    return True


async def settle_refund_hold(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    key: str,
    hold: OpenRefundHold,
    refund_id: str,
    payment_id: str,
    source: str,
) -> None:
    """The refund processed: give the hold back on the balance only. The caller writes the
    `refund` row for the same amount next, with no lot movement and
    `paired_with_inr=hold.amount_inr`, so the pair crosses no balance line and the lots,
    already drawn down by the hold, are not drawn down again."""
    await record_entry(
        session,
        tenant_id=tenant_id,
        delta=hold.amount_inr,
        reason="adjustment",
        ref=_release_ref(key),
        meta={
            "kind": REFUND_HOLD_SETTLED_KIND,
            "source": source,
            "payment_ref": payment_id,
            "refund_ref": refund_id,
            "hold_key": key,
        },
        paired_with_inr=-hold.amount_inr,
    )


__all__ = [
    "CLAIM_HOLD_REF_PREFIX",
    "OPEN_HOLDS_SQL",
    "REFUND_HOLD_KIND",
    "REFUND_HOLD_LABEL",
    "REFUND_HOLD_RELEASED_KIND",
    "REFUND_HOLD_RELEASED_LABEL",
    "REFUND_HOLD_ROW_SQL",
    "REFUND_HOLD_SETTLED_KIND",
    "REFUND_HOLD_SETTLED_LABEL",
    "OpenRefundHold",
    "claim_hold_key",
    "dashboard_hold_key",
    "hold_ref",
    "hold_refund",
    "open_refund_hold",
    "release_refund_hold",
    "settle_refund_hold",
]
