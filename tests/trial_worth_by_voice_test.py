"""What a running trial's calls were worth is priced per VOICE (`usage_summary.trial_absorbed_inr`).

The client's own screen says "N min free in trial (worth ₹X)". A Studio minute is sold at
the card's Studio rate and a Clear minute at the Clear rate, so a Studio test call priced at
the one Clear list rate understated what the trial gave away by the gap between the two.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from apps.api.billing.rates import PREMIUM_VOICE_TIER, VALUE_VOICE_TIER
from apps.api.billing.service import current_billing_month, rate_card_at, usage_summary
from apps.api.billing.trials import TRIAL_COVERED_META_KEY, start_trial
from apps.api.db.base import uuid7
from apps.api.db.session import tenant_session
from sqlalchemy import text
from tests.conftest import create_org_with_receptionist


async def _trial_tenant() -> tuple[uuid.UUID, uuid.UUID]:
    created = await create_org_with_receptionist(
        name="Trial Worth Business",
        slug=f"trialworth-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email=None,
        language="te-IN",
        created_by=None,
    )
    tenant_id = uuid.UUID(str(created["id"]))
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET plan_tier = 'prepaid' WHERE id = :t"), {"t": tenant_id}
        )
        await start_trial(session, tenant_id=tenant_id, days=7, actor_user_id=None)
    return tenant_id, uuid.UUID(str(created["agent_id"]))


async def _trial_call(
    tenant_id: uuid.UUID, agent_id: uuid.UUID, *, seconds: int, voice: str
) -> None:
    call_id = uuid7()
    now = datetime.now(UTC)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, "
                "to_e164, status, created_at, updated_at) VALUES (:i, :t, :a, :e, "
                "'outbound', '+919876500002', 'completed', :o, :o)"
            ),
            {
                "i": call_id,
                "t": tenant_id,
                "a": agent_id,
                "e": f"exec_{uuid.uuid4().hex[:12]}",
                "o": now,
            },
        )
        await session.execute(
            text(
                "INSERT INTO usage_events (id, tenant_id, call_id, unit_type, qty, "
                "unit_cost_paid, occurred_at, meta, created_at) VALUES (:i, :t, :c, "
                "'telephony_s', :q, 0.0050, :o, CAST(:m AS jsonb), now())"
            ),
            {
                "i": uuid7(),
                "t": tenant_id,
                "c": call_id,
                "q": seconds,
                "o": now,
                "m": json.dumps(
                    {"voice_tier": voice, TRIAL_COVERED_META_KEY: True, "tts_tier": "premium"}
                ),
            },
        )


async def test_a_studio_trial_minute_is_worth_the_studio_rate_not_the_clear_one() -> None:
    tenant_id, agent_id = await _trial_tenant()
    await _trial_call(tenant_id, agent_id, seconds=120, voice=PREMIUM_VOICE_TIER)
    await _trial_call(tenant_id, agent_id, seconds=60, voice=VALUE_VOICE_TIER)

    async with tenant_session(tenant_id) as session:
        usage = await usage_summary(session, tenant_id=tenant_id, month=current_billing_month())
        rates = (await rate_card_at(session, at=datetime.now(UTC))).list_rates()

    assert usage["trial"]["active"] is True
    assert usage["minutes_used"] == Decimal("3.00")
    expected = (
        Decimal("2") * rates.studio_inr_per_min + Decimal("1") * rates.clear_inr_per_min
    ).quantize(Decimal("0.01"))
    assert rates.studio_inr_per_min > rates.clear_inr_per_min
    assert usage["trial_absorbed_inr"] == expected
    assert usage["month_charges_inr"] == Decimal("0.00")
