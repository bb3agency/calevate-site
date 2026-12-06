"""A person the owner leaves out while a batch is in flight is not rung off the claim.

The dispatcher claims a batch, commits the claim, then dials one contact at a time. Leaving
someone out (`controls.leave_out`, `set_included`) only switches `included` off, which the
claim reads and the dial loop did not, so a person left out while the contact before them
was ringing was still called.
"""

from __future__ import annotations

import pytest
from apps.api.campaigns import controls
from apps.api.db.session import tenant_session
from apps.api.engine.fake import FakeEngine
from calevate_shared.engine import CallContext
from sqlalchemy import text
from tests.campaign_dispatch_audit_test import (  # noqa: F401 - autouse fixtures
    _calls_placed,
    _daytime,
    _launched,
    _roomy_platform_pool,
    _settle_what_this_module_started,
    _tick_one_campaign,
)


async def test_a_person_left_out_between_two_dials_is_not_rung(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, _, campaign_id, _, _ = await _launched(phones=("9876650001", "9876650002"))
    original = FakeEngine.start_outbound_call
    dialled: list[str] = []

    async def leave_out_after_first(self: FakeEngine, ref: str, to: str, ctx: CallContext) -> str:
        handle = await original(self, ref, to, ctx)
        dialled.append(to)
        if len(dialled) == 1:
            # The owner leaves #2 out while #1 rings: its own committed request.
            async with tenant_session(tenant_id) as session:
                await controls.leave_out(
                    session, tenant_id=tenant_id, campaign_id=campaign_id, phones=["9876650002"]
                )
        return handle

    monkeypatch.setattr(FakeEngine, "start_outbound_call", leave_out_after_first)
    await _tick_one_campaign(tenant_id, campaign_id)

    assert dialled == ["+919876650001"], f"a person left out was dialled off the claim: {dialled}"
    assert await _calls_placed(tenant_id) == 1
    async with tenant_session(tenant_id) as session:
        status, attempts, included, last_call = (
            await session.execute(
                text(
                    "SELECT status, attempts, included, last_call_id FROM campaign_contacts "
                    "WHERE campaign_id = :c AND phone_e164 = '+919876650002'"
                ),
                {"c": campaign_id},
            )
        ).one()
    # Nobody rang, so the claim is undone whole, and switched off it is not claimed again.
    assert (status, attempts, included, last_call) == ("pending", 0, False, None)


async def test_people_still_included_are_rung_as_before() -> None:
    tenant_id, _, campaign_id, _, _ = await _launched(phones=("9876660001", "9876660002"))
    await _tick_one_campaign(tenant_id, campaign_id)
    assert await _calls_placed(tenant_id) == 2
