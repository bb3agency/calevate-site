"""The ops rate card's cost, margin and break-even columns on the engine production runs.

Founder, 9 Nov 2026: "these calculations still seem to be wrong". The card's "next minute"
column was struck at the engine's minute, but the "cost this month" and "break-even" columns at
the base engine's legs, at the assumed 540 characters a minute and with no gateway fee, and the
month's plan fee was spread over a month that was a third over. Every column is now struck at
the deployment engine's own Studio minute (`rates.studio_minute_inr_per_min`), read here rather
than copied, from these inputs:

* payment gateway fee 2.36% of the sale; ₹95 to the dollar; 600 agent characters a call-minute;
* Cartesia Pro $5 a month for 100,000 characters (₹475), then $65 per million; Startup $49 for
  1,250,000, then $45 per million.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from apps.api.billing import credit_packs
from apps.api.billing.credit_packs import PACK_CATALOGUE
from apps.api.billing.rates import (
    MONEY_Q,
    ROUNDING,
    FloorInputs,
    SpeakingRateBasis,
    clear_cost_floor_at,
    studio_breakeven_call_minutes,
    studio_cost_inr_per_min_at_volume,
    studio_minute_inr_per_min,
)
from apps.api.billing.tts_volume import CartesiaVolume
from apps.api.core.fx import UsdInrRate
from apps.api.ops import config_routes

#: 00:00 IST on 10 Nov 2026: nine of November's thirty days are over.
_NINE_DAYS_IN = datetime(2026, 11, 9, 18, 30, tzinfo=UTC)
_FX = UsdInrRate(rate=Decimal("95"), source="test", as_of=None, basis="published")


def _inputs() -> FloorInputs:
    return FloorInputs(
        speaking_rate=SpeakingRateBasis(
            chars_per_call_minute=Decimal("600"),
            measured=True,
            calls=40,
            minimum_calls=20,
            window="2026-10..2026-11",
        ),
        usd_inr=Decimal("95"),
        usd_inr_source="test",
        gateway_fee=Decimal("0.0236"),
    )


@pytest.fixture
def _on_bolna(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(credit_packs, "deployment_engine", lambda: "bolna")


def _minute() -> Decimal:
    """Bolna's Studio minute before Cartesia and the gateway fee, as every column reads it."""
    return studio_minute_inr_per_min(engine="bolna", inputs=_inputs())


#: The gateway's 2.36% of the ₹6.00 Studio rate.
_GATEWAY_ON_SIX = Decimal("6.00") * Decimal("0.0236")


def _studio_month(
    minutes: str = "24", characters: str = "14400", attested: str | None = None
) -> config_routes._StudioMonth:
    return config_routes._studio_month(
        CartesiaVolume(
            month="2026-11", characters=Decimal(characters), call_minutes=Decimal(minutes)
        ),
        now=_NINE_DAYS_IN,
        engine="bolna",
        inputs=_inputs(),
        own_model_prompt_tokens=None,
        attested_bill_inr=None if attested is None else Decimal(attested),
    )


def _cells(studio: config_routes._StudioMonth) -> dict[str, config_routes.RateCardCellOut]:
    cells = config_routes._cells_out(
        PACK_CATALOGUE,
        studio=studio,
        clear=clear_cost_floor_at(_inputs().speaking_rate),
        own_model_prompt_tokens=None,
        inputs=_inputs(),
    )
    starter = [cell for cell in cells if cell.pack_id == "starter"]
    return {cell.voice_tier: cell for cell in starter}


def test_the_month_in_progress_is_projected_to_a_whole_month() -> None:
    studio = _studio_month()
    # 24 minutes in 9 of 30 days -> 80 minutes; 14,400 characters -> 48,000.
    assert studio.projected_call_minutes == Decimal("80")
    assert studio.projected_characters == Decimal("48000")


def test_the_first_hours_of_a_month_project_from_one_day() -> None:
    pace = config_routes._month_pace(datetime(2026, 10, 31, 20, 30, tzinfo=UTC))  # 02:00 IST
    assert pace.elapsed_days == Decimal("1")
    assert pace.month_days == 30


@pytest.mark.usefixtures("_on_bolna")
def test_clear_has_no_monthly_fee_so_its_average_minute_is_its_next_minute() -> None:
    clear = _cells(_studio_month())["clear"]
    assert clear.cost_inr_per_min_at_volume == clear.cost_floor_inr_per_min
    assert clear.gross_margin_pct_at_volume == clear.gross_margin_pct
    assert clear.breakeven_call_minutes is None


@pytest.mark.usefixtures("_on_bolna")
def test_studio_at_this_months_pace_spreads_the_plan_fee_over_the_projected_month() -> None:
    studio = _cells(_studio_month())["studio"]
    # Pro's ₹475 over 80 projected minutes (48,000 characters, inside the allotment), not over
    # the 24 minutes so far.
    expected = (_minute() + _GATEWAY_ON_SIX + Decimal(475) / 80).quantize(MONEY_Q, ROUNDING)
    assert studio.cost_inr_per_min_at_volume == str(expected)


@pytest.mark.usefixtures("_on_bolna")
def test_the_operators_recorded_invoice_replaces_the_list_price() -> None:
    studio = _cells(_studio_month(attested="520.00"))["studio"]
    expected = (_minute() + _GATEWAY_ON_SIX + Decimal(520) / 80).quantize(MONEY_Q, ROUNDING)
    assert studio.cost_inr_per_min_at_volume == str(expected)


@pytest.mark.usefixtures("_on_bolna")
def test_the_break_even_is_the_plan_fee_over_what_each_minute_leaves() -> None:
    studio = _cells(_studio_month())["studio"]
    found = studio_breakeven_call_minutes(
        Decimal("6.00"),
        minute_inr=_minute() + _GATEWAY_ON_SIX,
        chars_per_call_minute=Decimal("600"),
        usd_inr=Decimal("95"),
    )
    assert studio.breakeven_call_minutes == (None if found is None else str(found))
    # A minute that leaves ₹4.3230 for the plan fee breaks even at ₹475 / ₹4.3230 = 109.88,
    # so 110 minutes a month.
    assert studio_breakeven_call_minutes(
        Decimal("6.00"),
        minute_inr=Decimal("1.6770"),
        chars_per_call_minute=Decimal("600"),
        usd_inr=Decimal("95"),
    ) == Decimal("110")


def test_a_rate_that_no_volume_rescues_has_no_break_even() -> None:
    # The cheapest a minute can ever be: ₹1.6770 + Startup's ₹0.004275 x 600 = ₹4.2420.
    assert (
        studio_breakeven_call_minutes(
            Decimal("4.2420"),
            minute_inr=Decimal("1.6770"),
            chars_per_call_minute=Decimal("600"),
            usd_inr=Decimal("95"),
        )
        is None
    )


def test_a_month_with_no_minutes_has_no_average_minute() -> None:
    assert (
        studio_cost_inr_per_min_at_volume(
            call_minutes=Decimal("0"),
            characters=Decimal("0"),
            minute_inr=Decimal("1.6770"),
            usd_inr=Decimal("95"),
        )
        is None
    )


def test_the_volume_block_is_struck_on_the_same_engine_as_the_cells() -> None:
    volume = CartesiaVolume(
        month="2026-11", characters=Decimal("14400"), call_minutes=Decimal("24")
    )
    out = config_routes._cartesia_volume_out(volume, fx=_FX, studio=_studio_month())
    assert out.month_days_elapsed == "9.00"
    assert out.month_days == 30
    assert out.projected_call_minutes == "80"
    assert out.plan_bill_inr == "475.0000"
    assert out.plan_bill_attested is False
    assert out.plan_id == "pro"
    # Before the gateway fee.
    expected = (_minute() + Decimal(475) / 80).quantize(MONEY_Q, ROUNDING)
    assert out.cost_inr_per_min == str(expected)
    # On an engine on our own keys the write path refuses below the live floor itself (D-840).
    assert out.refusal_floor_inr_per_min == out.floor_inr_per_min
    assert out.refusal_floor_frozen is False
    assert out.modelled_chars_per_call_minute == "600"
    # 100 minutes on Pro: no overage on 60,000 characters.
    assert out.ladder[0].call_minutes == "100"
    ladder = (_minute() + Decimal(475) / 100).quantize(MONEY_Q, ROUNDING)
    assert out.ladder[0].cost_inr_per_min == str(ladder)


def test_a_ladder_row_refuses_a_volume_that_is_not_positive() -> None:
    with pytest.raises(ValueError, match="a ladder volume must be positive"):
        _studio_month().at_volume(Decimal(0))


def test_an_own_key_studio_minute_is_struck_only_at_its_inputs() -> None:
    from apps.api.billing import rates

    with pytest.raises(ValueError, match="none were passed"):
        rates.studio_minute_inr_per_min(engine="bolna", inputs=None)


def test_a_breakeven_refuses_a_speaking_rate_that_is_not_positive() -> None:
    from apps.api.billing import rates

    with pytest.raises(ValueError, match="a speaking rate must be positive"):
        rates.studio_breakeven_call_minutes(
            Decimal("6"),
            minute_inr=Decimal("1.5"),
            chars_per_call_minute=Decimal(0),
            usd_inr=Decimal("95"),
        )


def test_the_floor_the_boards_name_is_the_one_a_card_is_refused_at() -> None:
    """On our own keys the boards named the base engine's frozen floor, which nothing refuses on."""
    from apps.api.billing import rates

    inputs = _inputs()
    own = rates.engine_clear_floor("pipecat", inputs, own_model_prompt_tokens=4000)
    judged = rates.cost_floor_inr_per_min(
        "clear", engine="pipecat", own_model_prompt_tokens=4000, inputs=inputs
    )
    assert (own.inr_per_min, own.refusal_inr_per_min) == (judged, judged)
    assert own.basis == inputs.speaking_rate
    base = rates.engine_clear_floor("fake", inputs, own_model_prompt_tokens=None)
    assert base == clear_cost_floor_at(inputs.speaking_rate)
