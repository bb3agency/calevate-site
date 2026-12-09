"""The three per-tenant money locks are taken in one order: credit, then trial, then
spend state.

A first payment holds the credit lock when it converts the trial (`first_payment._unlock`)
and `end_trial` then takes the spend-state lock (`reset_client_counters`). The expiry sweep
takes the trial lock, then spend state. The post-call meter takes credit, then spend state
(`workers/pipeline._meter`). These tests run the payment and the sweep for real, each
holding its first lock while the others start, beside a transaction taking the meter's
locks in the meter's order. A cycle would show as Postgres `deadlock_detected` or as a
timeout.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest
from apps.api.billing.caps import lock_tenant_spend_state
from apps.api.billing.first_payment import on_payment_credited
from apps.api.billing.service import lock_tenant_credits
from apps.api.billing.trials import (
    TRIAL_CONVERTED,
    TRIAL_EXPIRED,
    end_trial,
    lock_tenant_trial,
    read_trial,
    start_trial,
)
from apps.api.db.session import tenant_session
from apps.workers.trials import _close_if_expired
from tests.conftest import create_org_with_receptionist

pytestmark = [pytest.mark.rls]

#: Far beyond Postgres' one-second `deadlock_timeout`, far below the test's patience.
SETTLE_S = 20


async def _tenant_on_trial() -> UUID:
    created = await create_org_with_receptionist(
        name="Lock Order Shop",
        slug=f"lock-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id = UUID(str(created["id"]))
    async with tenant_session(tenant_id) as session:
        trial = await read_trial(session, tenant_id=tenant_id)
        if trial is None or trial.status != "active":
            await start_trial(session, tenant_id=tenant_id, days=14, actor_user_id=None)
    return tenant_id


async def _meter_locks(tenant_id: UUID, start: asyncio.Event) -> None:
    """The meter's two locks in the meter's order, held to commit."""
    await start.wait()
    async with tenant_session(tenant_id) as session:
        await lock_tenant_credits(session, tenant_id)
        await lock_tenant_spend_state(session, tenant_id)


async def test_the_sweep_holding_the_trial_while_a_payment_holds_the_credit_lock() -> None:
    tenant_id = await _tenant_on_trial()
    pay_holds_credit = asyncio.Event()
    sweep_holds_trial = asyncio.Event()

    async def pay() -> bool:
        async with tenant_session(tenant_id) as session:
            await lock_tenant_credits(session, tenant_id)
            pay_holds_credit.set()
            await sweep_holds_trial.wait()
            return await on_payment_credited(
                session, tenant_id=tenant_id, amount_inr=Decimal("500.00"), via="manual_topup"
            )

    async def sweep() -> None:
        await pay_holds_credit.wait()
        # `_close_if_expired`'s order in one transaction: the trial lock, then `end_trial`,
        # which takes the spend-state lock.
        async with tenant_session(tenant_id) as session:
            await lock_tenant_trial(session, tenant_id)
            sweep_holds_trial.set()
            # Let the payment and the meter queue on their next locks first.
            await asyncio.sleep(0.5)
            await end_trial(session, tenant_id=tenant_id, outcome=TRIAL_EXPIRED, reason="ran out")

    paid, _, _ = await asyncio.wait_for(
        asyncio.gather(pay(), sweep(), _meter_locks(tenant_id, sweep_holds_trial)),
        timeout=SETTLE_S,
    )
    assert paid is True
    async with tenant_session(tenant_id) as session:
        trial = await read_trial(session, tenant_id=tenant_id)
    assert trial is not None and trial.status == TRIAL_EXPIRED
    assert trial.erase_after is None, "the payment keeps what the client built"


async def test_a_payment_converting_the_trial_while_the_sweep_and_the_meter_wait() -> None:
    tenant_id = await _tenant_on_trial()
    pay_holds_trial = asyncio.Event()

    async def pay() -> bool:
        async with tenant_session(tenant_id) as session:
            await lock_tenant_credits(session, tenant_id)
            await lock_tenant_trial(session, tenant_id)
            pay_holds_trial.set()
            await asyncio.sleep(0.5)
            return await on_payment_credited(
                session, tenant_id=tenant_id, amount_inr=Decimal("500.00"), via="manual_topup"
            )

    async def sweep() -> bool:
        await pay_holds_trial.wait()
        return await _close_if_expired(tenant_id, now=datetime.now(UTC) + timedelta(days=60))

    paid, swept, _ = await asyncio.wait_for(
        asyncio.gather(pay(), sweep(), _meter_locks(tenant_id, pay_holds_trial)),
        timeout=SETTLE_S,
    )
    assert paid is True
    assert swept is False
    async with tenant_session(tenant_id) as session:
        trial = await read_trial(session, tenant_id=tenant_id)
    assert trial is not None and trial.status == TRIAL_CONVERTED
