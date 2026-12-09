"""Every rupee amount a client is charged or credited from a console setting is whole paise.

The platform fee is ordered at its amount rounded to paise and settled only by a payment
equal to the fee (`platform_fee.record_payment`), so a fee of ₹999.995 was ordered as
₹1,000.00, the payment was refused as the wrong amount and outbound stayed paused. The AI
help block is published rounded and must be echoed exactly, so ₹500.005 could never be
bought. The referral reward and the extra call line reach a ledger and a price list.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from apps.api.core.errors import ProblemError
from apps.api.ops.config_service import validated_value

RUPEE_SETTINGS = (
    "platform_fee_inr",
    "partner_referral_reward_inr",
    "extra_call_line_inr_per_month",
    "ai_overage_block_inr",
)


@pytest.mark.parametrize("key", RUPEE_SETTINGS)
def test_a_sub_paisa_amount_is_refused_at_the_console(key: str) -> None:
    with pytest.raises(ProblemError) as refused:
        validated_value(key, "999.995")
    assert refused.value.code == "config_value_invalid"


@pytest.mark.parametrize("key", RUPEE_SETTINGS)
def test_whole_paise_and_trailing_zeros_are_accepted(key: str) -> None:
    assert Decimal(validated_value(key, "999.99")) == Decimal("999.99")
    assert Decimal(validated_value(key, "1000.000")) == Decimal("1000")
