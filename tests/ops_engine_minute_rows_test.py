"""The ops console's per-minute rate rows say which rate a client is sold (D-681).

The rung comes from `billing/engine_minutes.client_rungs`, so the panel cannot disagree with
the debit about what is on sale.
"""

from __future__ import annotations

import pytest
from apps.api.billing import engine_minutes
from apps.api.billing.engine_minutes import CARRIER_RATE_KEY, priced_rate_keys
from apps.api.billing.payment_routes import voice_tier_not_offered
from apps.api.ops.engine_minute_routes import _row


def test_the_clear_minute_is_sold_as_clear_and_the_studio_minute_as_studio() -> None:
    sold = {key: _row("bolna", key, None).sold_as for key in priced_rate_keys("bolna")}
    assert sold == {"studio": "Clear", "byok_llm_voice": "Studio", CARRIER_RATE_KEY: None}


def test_an_unattested_row_is_not_billable_whatever_it_is_sold_as() -> None:
    row = _row("bolna", "studio", None)
    assert row.billable is False
    assert row.inr_per_min is None


def test_each_row_states_the_step_the_meter_bills_it_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """The panel's "billed in N-second steps" comes from the meter's own constant, so a changed
    pulse moves the sentence with the debit (G8-3)."""
    monkeypatch.setitem(engine_minutes.PULSE_SECONDS, "bolna", 45)
    assert _row("bolna", "studio", None).billed_in_seconds == 45
    assert _row("bolna", CARRIER_RATE_KEY, None).billed_in_seconds == 45


def test_the_rate_card_holds_back_studio_until_it_is_ready_and_clear_elsewhere() -> None:
    bolna = voice_tier_not_offered("bolna", studio_ready=False)
    other = voice_tier_not_offered("fake", studio_ready=False)
    assert bolna is not None and bolna[0] == "studio"
    assert other is not None and other[0] == "clear"
    for _tier, notice in (bolna, other):
        # The rate card is public and client-facing (D-679): no provider is named.
        for vendor in ("Bolna", "Cartesia", "Sarvam"):
            assert vendor.lower() not in notice.lower()
