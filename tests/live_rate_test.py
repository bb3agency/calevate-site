"""Money while calls run (W9.3): the live calls priced from the server's own rates, each at
its rung on the lot the next minute is drawn from; nothing quoted on a trial or without a
lot, and a trial test call not counted."""

from __future__ import annotations

import uuid
from decimal import Decimal

from apps.api.billing import wallet
from apps.api.billing.engine_minutes import clear_rate_key
from apps.api.billing.trials import start_trial
from apps.api.campaigns.estimate import _voice_tier
from apps.api.db.session import tenant_session
from sqlalchemy import text
from tests.credit_lots_helpers import add_lot, make_tenant

RATES = (Decimal("4.50"), Decimal("6.00"))


async def _live_call(
    tenant_id: uuid.UUID, *, rate_key: str, trial: bool = False, engine: str = "bolna"
) -> None:
    ref = f"{engine}:{uuid.uuid4().hex[:12]}"
    async with tenant_session(tenant_id) as session:
        agent_id = (await session.execute(text("SELECT id FROM agents LIMIT 1"))).scalar_one()
        await session.execute(
            text(
                "INSERT INTO engine_agent_routes (engine, engine_agent_ref, tenant_id, agent_id, "
                "active, engine_rate_key, created_at, updated_at) VALUES (:e, :ref, :t, "
                ":a, false, :k, now(), now())"
            ),
            {"e": engine, "ref": ref, "t": tenant_id, "a": agent_id, "k": rate_key},
        )
        call_id = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, engine_agent_ref, "
                "direction, status, to_e164, trial_call, created_at, updated_at) VALUES (:id, :t, "
                ":a, :e, :ref, 'outbound', 'in_progress', '+919000000001', :trial, "
                # A trial call dated outside the shared line's horizon
                # (`trial_lines_in_use`), so it holds no other suite's trial line.
                "CASE WHEN :trial THEN now() - interval '1 day' ELSE now() END, now())"
            ),
            {
                "id": call_id,
                "t": tenant_id,
                "a": agent_id,
                "e": f"exec_{call_id.hex[:10]}",
                "ref": ref,
                "trial": trial,
            },
        )


async def _rate(tenant_id: uuid.UUID) -> wallet.LiveRate:
    async with tenant_session(tenant_id) as session:
        return await wallet.live_rate(session, tenant_id=tenant_id)


async def test_each_live_call_is_priced_at_its_own_rung() -> None:
    tenant_id = await make_tenant("live")
    await add_lot(tenant_id, credits_inr="1000.00", rates=RATES)
    await _live_call(tenant_id, rate_key=clear_rate_key("bolna"))
    await _live_call(tenant_id, rate_key="byok_llm_voice")
    await _live_call(tenant_id, rate_key="byok_llm_voice", trial=True)
    rate = await _rate(tenant_id)
    assert rate.calls == 2
    assert rate.inr_per_min == Decimal("10.50")


async def test_calls_on_two_engines_at_once_are_each_priced_on_their_own() -> None:
    """Calls finish on the engine they began on, so during a switch both are live together."""
    tenant_id = await make_tenant("live")
    await add_lot(tenant_id, credits_inr="1000.00", rates=RATES)
    await _live_call(tenant_id, rate_key="byok_llm_voice", engine="pipecat")
    await _live_call(tenant_id, rate_key="studio", engine="pipecat")
    await _live_call(tenant_id, rate_key="byok_llm_voice", engine="bolna")
    assert await _rate(tenant_id) == wallet.LiveRate(calls=3, inr_per_min=Decimal("16.50"))


async def test_a_campaigns_estimate_is_at_the_rung_of_the_engine_it_calls_on() -> None:
    tenant_id = await make_tenant("estimate")
    await _live_call(tenant_id, rate_key="byok_llm_voice", engine="bolna")
    async with tenant_session(tenant_id) as session:
        agent_id = (await session.execute(text("SELECT id FROM agents LIMIT 1"))).scalar_one()
        await session.execute(
            text("UPDATE engine_agent_routes SET active = (engine = 'bolna') WHERE agent_id = :a"),
            {"a": agent_id},
        )
        assert (
            await _voice_tier(
                session, tenant_id=tenant_id, campaign_id=uuid.uuid4(), agent_id=agent_id
            )
            == "studio"
        )


async def test_nothing_is_quoted_without_credit_or_with_nothing_live() -> None:
    tenant_id = await make_tenant("live")
    assert await _rate(tenant_id) == wallet.LiveRate(calls=0, inr_per_min=None)
    await _live_call(tenant_id, rate_key="byok_llm_voice")
    assert await _rate(tenant_id) == wallet.LiveRate(calls=1, inr_per_min=None)


async def test_a_call_whose_voice_has_no_rate_is_counted_and_no_total_is_guessed() -> None:
    tenant_id = await make_tenant("live")
    await add_lot(tenant_id, credits_inr="1000.00", rates=RATES)
    await _live_call(tenant_id, rate_key="byok_llm_voice")
    await _live_call(tenant_id, rate_key="platform")
    assert await _rate(tenant_id) == wallet.LiveRate(calls=2, inr_per_min=None)


async def test_the_screen_reads_the_rate_over_http() -> None:
    from tests.account_settings_routes_test import _client, _headers, _make_tenant

    tenant_id, slug, token = await _make_tenant()
    async with _client() as http:
        quiet = await http.get("/v1/billing/wallet/live-rate", headers=_headers(slug, token))
        await add_lot(tenant_id, credits_inr="1000.00", rates=RATES)
        await _live_call(tenant_id, rate_key="byok_llm_voice")
        live = await http.get("/v1/billing/wallet/live-rate", headers=_headers(slug, token))
    assert quiet.json() == {"calls": 0, "inr_per_min": None}
    assert live.json() == {"calls": 1, "inr_per_min": "6.00"}


async def test_a_trial_on_us_quotes_no_rate() -> None:
    tenant_id = await make_tenant("live")
    await add_lot(tenant_id, credits_inr="1000.00", rates=RATES)
    async with tenant_session(tenant_id) as session:
        await start_trial(session, tenant_id=tenant_id, days=7, actor_user_id=None)
    await _live_call(tenant_id, rate_key="byok_llm_voice")
    assert (await _rate(tenant_id)).inr_per_min is None
