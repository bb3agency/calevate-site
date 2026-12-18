"""Holding credit that may be leaving, and giving it back if it does not leave.

A hold is an `adjustment` debit keyed by its caller (`<kind>:<id>`) that takes the credit
off the lots as well as the balance, so everything that reads either — the outbound and
inbound credit gates, the runway, the balance a client sees — treats it as gone at once.
A release is the compensating `adjustment` credit (hard rule 4), put back on the lots the
hold took it from. Disputes hold a disputed payment (`disputes`); refunds hold the credit
of a refund that has been asked for and not yet processed (`refund_hold`).

Both functions run inside the caller's transaction under `lock_tenant_credits`, which
`record_entry` and the caller's idempotency lookup take.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.lots import LotSplit, read_lot, return_credits, split_meta
from apps.api.billing.service import (
    EntryLot,
    LotRates,
    apply_credit_to_lots,
    find_entry_by_ref,
    find_topup,
    purchase_lot_of_entry,
    rate_card_at,
    record_entry,
    remove_credit_from_lots,
)


async def hold_credit(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    amount_inr: Decimal,
    ref: str,
    paid_entry_id: UUID | None,
    meta: dict[str, Any],
) -> list[LotSplit]:
    """Write the hold: credit off the lots (the purchase's own lot first when
    `paid_entry_id` names it), then the keyed debit carrying what the lots gave up.
    Returns the splits. `allow_negative`: the money is leaving whether or not the client
    has already spent it."""
    removal = await remove_credit_from_lots(
        session, tenant_id=tenant_id, corrected_entry_id=paid_entry_id, amount_inr=amount_inr
    )
    row_meta = dict(meta)
    if removal.splits:
        row_meta["lots"] = split_meta(removal.splits)
    if removal.expiry_restated_inr > 0:
        # The part of the hold met from credit that had lapsed: given back by a
        # compensating row, so a release must not credit it a second time.
        row_meta["expiry_restated_inr"] = str(removal.expiry_restated_inr)
    # How far the hold restated the purchase's lot down, always written (zero included) so a
    # release can tell this hold from one written before the key existed.
    row_meta["lot_restated_inr"] = str(removal.lot_restated_inr)
    await record_entry(
        session,
        tenant_id=tenant_id,
        delta=-amount_inr,
        reason="adjustment",
        ref=ref,
        meta=row_meta,
        allow_negative=True,
        paired_with_inr=removal.expiry_restated_inr,
    )
    return removal.splits


async def _return_to_held_lots(
    session: AsyncSession,
    *,
    lot: EntryLot | None,
    lot_restated: Decimal,
    taken: Any,
    amount: Decimal,
    balance_after: Decimal,
) -> Decimal:
    """Give a released hold's credit back where the hold took it, after the release has
    repaid any overdraft (plan §0 Q5); return how much credit went back.

    First the purchase's own lot, if the hold restated it down (`lot_restated`): its
    `credits_total` back in full, its `credits_remaining` by what the restatement took off
    it (the restatement less the splits that met its shortfall). Then each `meta.lots`
    split to its lot, in the order taken. A lot that can no longer take credit back
    (lapsed, re-priced) is skipped and its share is left for the caller to place."""
    overdraft_before = max(-(balance_after - amount), Decimal("0"))
    budget = amount - min(amount, overdraft_before)
    returned = Decimal("0")
    if lot is not None and lot_restated > 0:
        shortfall = sum((Decimal(str(s["credits"])) for s in taken or []), Decimal("0"))
        give = min(max(lot_restated - shortfall, Decimal("0")), budget)
        if await return_credits(session, lot_id=lot.lot_id, credits_inr=give, sold=lot_restated):
            returned += give
    for split in taken or []:
        lot_id = split.get("lot_id")
        give = min(Decimal(str(split["credits"])), budget - returned)
        if lot_id is None or give <= 0:
            continue
        if await return_credits(session, lot_id=UUID(lot_id), credits_inr=give):
            returned += give
    return returned


async def release_credit_hold(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    hold_entry_id: UUID,
    hold_amount_inr: Decimal,
    ref: str,
    meta: dict[str, Any],
    payment_id: str,
) -> None:
    """Write the release of one hold: the compensating credit under `ref`, then the credit
    back onto the lots the hold took it from. The caller has checked, under the credit
    lock, that this hold is not already released."""
    # What the hold actually took: its own row, less any lapsed credit the hold was met
    # from and that a compensating row already gave back.
    restated, taken, lot_restated = (
        await session.execute(
            text(
                "SELECT meta->>'expiry_restated_inr', meta->'lots', meta->>'lot_restated_inr' "
                "FROM credit_ledger WHERE id = :id"
            ),
            {"id": hold_entry_id},
        )
    ).one()
    amount = abs(hold_amount_inr) - Decimal(str(restated or 0))
    balance = await record_entry(
        session,
        tenant_id=tenant_id,
        delta=amount,
        reason="adjustment",
        ref=ref,
        meta=meta,
        allow_zero=True,
    )
    released = await find_entry_by_ref(session, tenant_id=tenant_id, reason="adjustment", ref=ref)
    assert released is not None
    paid = await find_topup(session, tenant_id=tenant_id, ref=payment_id)
    lot = (
        None
        if paid is None
        else await purchase_lot_of_entry(
            session, tenant_id=tenant_id, ledger_entry_id=paid.entry_id
        )
    )
    # THE CREDIT GOES BACK WHERE THE HOLD TOOK IT FROM. A hold larger than what was left on
    # the purchase's lot was met from later lots too (`meta.lots`), and restating the whole
    # release onto the one lot moved that credit to that purchase's rates and left its lot
    # claiming a purchase larger than the one made. A hold written before
    # `lot_restated_inr` existed records too little to undo it, and keeps the restatement.
    legacy = lot_restated is None
    returned = (
        Decimal("0")
        if legacy
        else await _return_to_held_lots(
            session,
            lot=lot,
            lot_restated=Decimal(str(lot_restated)),
            taken=taken,
            amount=amount,
            balance_after=balance.amount_inr,
        )
    )
    if returned >= amount:
        return
    # What is left: the overdraft the release repays, the part of the hold that reached no
    # lot, and the share of a lot that could no longer take it back. It opens its own lot,
    # at the purchase's rates when there is one.
    purchase = None if lot is None else await read_lot(session, lot_id=lot.lot_id)
    await apply_credit_to_lots(
        session,
        tenant_id=tenant_id,
        credits_inr=amount - returned,
        balance_after=balance.amount_inr - returned,
        rates=(
            LotRates(
                clear_inr_per_min=purchase.clear_inr_per_min,
                studio_inr_per_min=purchase.studio_inr_per_min,
            )
            if purchase is not None
            else (await rate_card_at(session, at=datetime.now(UTC))).for_purchase(
                pack_id=None, amount_inr=amount
            )
        ),
        source="topup",
        pack_id=None,
        ledger_entry_id=released.entry_id,
        restate_lot_id=lot.lot_id if legacy and lot is not None else None,
    )


__all__ = ["hold_credit", "release_credit_hold"]
