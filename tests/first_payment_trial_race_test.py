"""A first payment and the trial sweep ending the same trial at once (D-697).

`_unlock` read the trial before taking the trial lock, so a payment that read "active"
while the sweep was expiring it then reached `end_trial` after the sweep committed and was
refused `no_open_trial`: the webhook's credit rolled back and a manual top-up answered 409.
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from uuid import UUID

import pytest
from apps.api.billing.first_payment import on_payment_credited
from apps.api.billing.trials import TRIAL_EXPIRED, end_trial, read_trial, start_trial
from apps.api.db.session import tenant_session
from tests.conftest import create_org_with_receptionist

pytestmark = [pytest.mark.rls]


async def _tenant() -> UUID:
    created = await create_org_with_receptionist(
        name="Race Clinic",
        slug=f"race-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    return UUID(str(created["id"]))


async def test_a_first_payment_racing_the_sweep_that_ends_its_trial_still_lands() -> None:
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        if (trial := await read_trial(session, tenant_id=tenant_id)) is None or (
            trial.status != "active"
        ):
            await start_trial(session, tenant_id=tenant_id, days=14, actor_user_id=None)
    ended = asyncio.Event()
    release = asyncio.Event()

    async def sweep() -> None:
        async with tenant_session(tenant_id) as session:
            await end_trial(
                session, tenant_id=tenant_id, outcome=TRIAL_EXPIRED, reason="ran out"
            )
            ended.set()
            await release.wait()

    async def pay() -> bool:
        await ended.wait()
        async with tenant_session(tenant_id) as session:
            return await on_payment_credited(
                session, tenant_id=tenant_id, amount_inr=Decimal("500.00"), via="manual_topup"
            )

    swept = asyncio.create_task(sweep())
    paid = asyncio.create_task(pay())
    await ended.wait()
    await asyncio.sleep(0.3)
    release.set()
    await swept
    assert await paid is True
    async with tenant_session(tenant_id) as session:
        trial = await read_trial(session, tenant_id=tenant_id)
    assert trial is not None and trial.status == TRIAL_EXPIRED
    assert trial.erase_after is None, "the payment keeps what the client built"


async def test_the_sweep_racing_a_first_payment_that_converts_its_trial_is_not_a_failure() -> (
    None
):
    """The mirror: the sweep read the trial as active while a payment was converting it,
    then `end_trial` refused it `no_open_trial`, counted as a failed tenant and alarmed."""
    from datetime import UTC, datetime, timedelta

    from apps.api.billing.trials import TRIAL_CONVERTED
    from apps.workers.trials import _close_if_expired

    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        if (trial := await read_trial(session, tenant_id=tenant_id)) is None or (
            trial.status != "active"
        ):
            await start_trial(session, tenant_id=tenant_id, days=14, actor_user_id=None)
    converted = asyncio.Event()
    release = asyncio.Event()

    async def pay() -> None:
        async with tenant_session(tenant_id) as session:
            assert await on_payment_credited(
                session, tenant_id=tenant_id, amount_inr=Decimal("500.00"), via="manual_topup"
            )
            converted.set()
            await release.wait()

    async def sweep() -> bool:
        await converted.wait()
        return await _close_if_expired(tenant_id, now=datetime.now(UTC) + timedelta(days=60))

    paid = asyncio.create_task(pay())
    swept = asyncio.create_task(sweep())
    await converted.wait()
    await asyncio.sleep(0.3)
    release.set()
    await paid
    assert await swept is False
    async with tenant_session(tenant_id) as session:
        trial = await read_trial(session, tenant_id=tenant_id)
    assert trial is not None and trial.status == TRIAL_CONVERTED
