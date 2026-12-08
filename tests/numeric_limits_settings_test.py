"""Numeric limits an operator moves without a deploy, and the filler delay a business sets per
agent or for the account (D-1064).

Each console setting's default is the value the code held before, so nothing moves on the
wire until someone saves a different one; each is read live by its one resolver.
"""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal

import pytest
from apps.api.agents import call_handling, prompts
from apps.api.agents.call_handling import CallSettings, resolve_settings
from apps.api.agents.service import (
    _load_agent,
    _to_config,
    call_cap_default_s,
    effective_call_cap,
)
from apps.api.billing.payment_routes import read_topup_capability
from apps.api.billing.service import crossed_downwards, platform_low_balance_line
from apps.api.billing.topup_band import assert_band_holds, topup_max_inr, topup_min_inr
from apps.api.core.errors import ProblemError
from apps.api.core.platform_config import LIVE, LIVE_AGENTS, applies_rule
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import get_engine
from apps.api.engine.thinnest import ThinnestEngine
from apps.api.ops import config_service
from apps.api.ops.config_service import validated_value
from apps.api.quality.sampling import qa_sample_rate
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from tests.call_handling_test import _client, _tenant

#: Each new setting, the value the code held before it, a value inside its range and one
#: outside, and when a save applies.
SETTINGS = (
    ("thinnest_turn_silence_ms", 250, 3000, 3001, LIVE_AGENTS),
    ("thinnest_nudge_count", 1, 5, 6, LIVE_AGENTS),
    ("thinnest_end_after_silence_seconds", 20, 5, 4, LIVE_AGENTS),
    ("thinnest_reask_after_ms", 5000, 1500, 1450, LIVE_AGENTS),
    ("agent_call_cap_default_seconds", 600, 3600, 59, LIVE_AGENTS),
    ("qa_sample_percent", 5, 100, 0, LIVE),
    ("wallet_topup_min_inr", Decimal("100.00"), "1.00", "0.50", LIVE),
    ("wallet_topup_max_inr", Decimal("100000.00"), "1000000.00", "1000000.01", LIVE),
    ("wallet_low_balance_default_inr", Decimal("200.00"), "1.00", "0.99", LIVE),
)


@pytest.mark.parametrize(("key", "default", "inside", "outside", "applies"), SETTINGS)
def test_each_keeps_the_old_value_takes_its_range_and_says_when_it_applies(
    key: str, default: object, inside: object, outside: object, applies: str
) -> None:
    assert getattr(get_settings(), key) == default
    validated_value(key, inside)
    with pytest.raises(ProblemError):
        validated_value(key, outside)
    assert applies_rule(key).applies == applies


def test_a_money_setting_refuses_a_fraction_of_a_paisa() -> None:
    with pytest.raises(ProblemError):
        validated_value("wallet_topup_min_inr", "100.005")


def test_the_platform_level_of_the_call_settings_is_the_consoles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "thinnest_turn_silence_ms", 400)
    monkeypatch.setattr(settings, "thinnest_nudge_count", 3)
    monkeypatch.setattr(settings, "thinnest_end_after_silence_seconds", 45)
    monkeypatch.setattr(settings, "thinnest_reask_after_ms", 7000)
    monkeypatch.setattr(settings, "thinnest_thinking_delay_ms", 1200)
    platform = resolve_settings(CallSettings(), CallSettings()).values
    assert (
        platform.turn_silence_ms,
        platform.nudge_count,
        platform.end_after_silence_seconds,
        platform.reask_after_ms,
        platform.thinking_delay_ms,
    ) == (400, 3, 45, 7000, 1200)
    # The timer agent keeps its own console value.
    assert (
        call_handling.platform_turn_silence_ms("timer") == settings.thinnest_timer_turn_silence_ms
    )
    # An agent's and an account's values still win.
    chosen = resolve_settings(CallSettings(thinking_delay_ms=900), CallSettings(nudge_count=2))
    assert chosen.values.thinking_delay_ms == 900
    assert chosen.sources["thinking_delay_ms"] == "agent"
    assert chosen.sources["nudge_count"] == "organization"


async def test_the_filler_delay_columns_hold_the_vendor_range() -> None:
    tenant_id, agent_id, _ = await _tenant()
    for table, column, row_id in (
        ("agents", "thinking_delay_ms", agent_id),
        ("organizations", "default_thinking_delay_ms", tenant_id),
    ):
        for bad in (199, 5001):
            with pytest.raises(IntegrityError):
                async with tenant_session(tenant_id) as session:
                    await session.execute(
                        text(f"UPDATE {table} SET {column} = :v WHERE id = :id"),
                        {"v": bad, "id": row_id},
                    )


async def test_the_published_filler_delay_resolves_agent_then_account_then_console(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id, agent_id, headers = await _tenant()
    async with tenant_session(tenant_id) as session:
        await prompts.write_prompt_version(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            body="Greet the caller and take their order.",
            notes=None,
            created_by=None,
        )

    async def published() -> int:
        async with tenant_session(tenant_id) as session:
            row = await _load_agent(session, tenant_id, agent_id)
        return _to_config(tenant_id, row, engine=get_engine()).thinking_delay_ms

    assert await published() == 3500
    monkeypatch.setattr(get_settings(), "thinnest_thinking_delay_ms", 2500)
    assert await published() == 2500
    async with _client() as client:
        put = await client.put(
            "/v1/organization/call-handling",
            headers=headers,
            json={"turn_silence_ms": None, "end_call_on_finish": None, "thinking_delay_ms": 1500},
        )
        assert put.status_code == 200, put.text
        assert put.json()["thinking_delay_ms_effective"] == 1500
        assert await published() == 1500
        patched = await client.patch(
            f"/v1/agents/{agent_id}/call-handling",
            headers=headers,
            json={"thinking_delay_ms": 800},
        )
        assert patched.status_code == 200, patched.text
        body = patched.json()
        assert (body["thinking_delay_ms"], body["thinking_delay_ms_source"]) == (800, "agent")
        assert body["organization_thinking_delay_ms"] == 1500
        assert body["bounds"]["platform_thinking_delay_ms"] == 2500
        assert await published() == 800
        cleared = await client.patch(
            f"/v1/agents/{agent_id}/call-handling",
            headers=headers,
            json={"thinking_delay_ms": None},
        )
        assert cleared.json()["thinking_delay_ms_source"] == "organization"


@pytest.mark.parametrize("bad", [199, 5001])
async def test_a_filler_delay_out_of_range_is_refused_in_words(bad: int) -> None:
    _tenant_id, agent_id, headers = await _tenant()
    async with _client() as client:
        response = await client.patch(
            f"/v1/agents/{agent_id}/call-handling",
            headers=headers,
            json={"thinking_delay_ms": bad},
        )
    assert response.status_code == 422, response.text
    assert response.json()["type"].endswith("/call_setting_out_of_range")


def test_the_call_cap_default_is_the_consoles_held_to_the_engines_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "agent_call_cap_default_seconds", 900)
    assert effective_call_cap(None) == 900
    assert effective_call_cap(300) == 300
    monkeypatch.setattr(get_settings(), "agent_call_cap_default_seconds", 3600)
    # ThinnestAI runs a call for at most 20 minutes.
    assert call_cap_default_s(ThinnestEngine(api_key="ta_live_test")) == 1200


def test_the_qa_share_is_the_consoles(monkeypatch: pytest.MonkeyPatch) -> None:
    assert qa_sample_rate() == 0.05
    monkeypatch.setattr(get_settings(), "qa_sample_percent", 20)
    assert qa_sample_rate() == 0.2


def test_the_low_balance_line_of_a_client_with_none_is_the_consoles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "wallet_low_balance_default_inr", Decimal("500.00"))
    assert platform_low_balance_line() == Decimal("500.00")
    assert crossed_downwards(Decimal("600"), Decimal("400")) == "low"
    assert crossed_downwards(Decimal("600"), Decimal("550")) is None


async def test_the_top_up_band_is_the_consoles_and_cannot_be_inverted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "wallet_topup_min_inr", Decimal("250.00"))
    monkeypatch.setattr(get_settings(), "wallet_topup_max_inr", Decimal("5000.00"))
    assert (topup_min_inr(), topup_max_inr()) == (Decimal("250.00"), Decimal("5000.00"))
    capability = await read_topup_capability(None)  # type: ignore[arg-type]
    assert (capability.min_topup_inr, capability.max_topup_inr) == ("250.00", "5000.00")
    # The check reads the OTHER limit as committed (row, else environment or default), not
    # this process's cached view: the defaults here are ₹100 and ₹1,00,000.
    async with untenanted_session() as session:
        await assert_band_holds(session, "wallet_topup_min_inr", "100000.00")
        with pytest.raises(ProblemError) as raised:
            await assert_band_holds(session, "wallet_topup_min_inr", "100000.01")
        assert raised.value.code == "topup_band_inverted"
        with pytest.raises(ProblemError):
            await assert_band_holds(session, "wallet_topup_max_inr", "99.99")
        # The console's save runs the same check.
        with pytest.raises(ProblemError):
            await config_service._gated_value(session, "wallet_topup_max_inr", "99.00")


async def test_a_floor_and_a_ceiling_saved_at_once_cannot_invert_the_band() -> None:
    """Two operators: one raises the floor to ₹5,000 while the other lowers the ceiling to
    ₹1,000. The console's lock is per key, so without one lock for the band each save's
    check reads the other limit's old value and both land."""
    admin_id = uuid.uuid4()
    async with untenanted_session() as session:
        await session.execute(
            text(
                "INSERT INTO admin_users (id, name, role, created_at, updated_at) "
                "VALUES (:id, 'Ops', 'superadmin', now(), now())"
            ),
            {"id": admin_id},
        )
    floor_checked = asyncio.Event()
    release_floor = asyncio.Event()

    async def raise_floor() -> None:
        async with untenanted_session() as session:
            await config_service._gated_value(session, "wallet_topup_min_inr", "5000.00")
            await session.execute(
                text(
                    "INSERT INTO platform_settings (key, value, updated_by, note) "
                    "VALUES ('wallet_topup_min_inr', CAST('\"5000.00\"' AS jsonb), :by, 't')"
                ),
                {"by": admin_id},
            )
            floor_checked.set()
            await release_floor.wait()

    async def lower_ceiling() -> None:
        await floor_checked.wait()
        async with untenanted_session() as session:
            await config_service._gated_value(session, "wallet_topup_max_inr", "1000.00")

    try:
        floor = asyncio.create_task(raise_floor())
        ceiling = asyncio.create_task(lower_ceiling())
        await floor_checked.wait()
        await asyncio.sleep(0.3)
        release_floor.set()
        await floor
        with pytest.raises(ProblemError) as raised:
            await ceiling
        assert raised.value.code == "topup_band_inverted"
    finally:
        async with untenanted_session() as session:
            await session.execute(
                text("DELETE FROM platform_settings WHERE key = 'wallet_topup_min_inr'")
            )
