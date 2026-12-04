"""What a campaign is likely to cost before it starts (W9.4): "About ₹A to ₹B for this list".

Every input is this account's own: the people still to be called, the campaign's tries per
person, how often this account's calls were answered and how long the answered ones lasted
over the last 30 days, and the rate the account's next minute is charged at
(`billing/lots.voice_tier_rates`, the oldest open credit lot, which is what a call is
debited from). Minutes are billed in whole 30-second steps (`rates.client_billed_minutes`),
so each sampled call is priced the way the wallet would price it.

With too few calls to learn from, or no credit lot to read a rate from, the answer is
UNKNOWN and says which, never a guess from a card or another account.

The range:
* low: everyone tried once, answered calls at the median length;
* high: every try used, answered calls at the 75th-percentile length.
Unanswered dials are priced at what they actually cost on average (most cost nothing, a
voicemail or a call that rang through is billed by its length).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Final, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.agents.voices import voice_tier
from apps.api.billing.engine_minutes import client_voice_tier
from apps.api.billing.lots import voice_tier_rates
from apps.api.billing.rates import ROUNDING, VoiceTier, client_billed_minutes
from apps.api.billing.service import PAISE
from apps.api.campaigns.service import retry_policy_view
from apps.api.core.errors import ProblemError

#: How far back the account's own calls are read.
LOOKBACK_DAYS: Final = 30
#: The fewest dials, and answered calls among them, an estimate is struck from. Below this
#: an answered share or a length is noise, so the estimate is unknown instead.
MIN_DIALS: Final = 20
MIN_ANSWERED: Final = 5
#: The most recent calls read; enough for a stable median, bounded for one request.
SAMPLE_MAX: Final = 5000

_ENDED: Final = ("completed", "failed", "no_answer", "busy", "voicemail")

Unknown = Literal["no_people", "too_few_calls", "no_credit"]


@dataclass(frozen=True, slots=True)
class CostEstimate:
    people: int
    tries: int
    voice_tier: VoiceTier
    dials_sampled: int
    answered_sampled: int
    #: The account's rate for the next minute on this voice; None with no open credit lot.
    inr_per_min: Decimal | None
    low_inr: Decimal | None
    high_inr: Decimal | None
    unknown: Unknown | None


async def _voice_tier(
    session: AsyncSession, *, tenant_id: UUID, campaign_id: UUID, agent_id: UUID
) -> VoiceTier:
    """The rung this campaign's calls bill on: the engine band its own engine agent (or its
    agent's) was published on, else the agent's voice (`agents/voices.voice_tier`)."""
    route = (
        await session.execute(
            text(
                # The routes table is global (un-RLS'd), so the tenant is named here.
                "SELECT engine, engine_rate_key FROM engine_agent_routes WHERE active "
                "AND engine_rate_key IS NOT NULL AND tenant_id = :tid "
                "AND (campaign_id = :cid OR (agent_id = :aid AND campaign_id IS NULL "
                "AND inbound_line_id IS NULL)) "
                "ORDER BY (campaign_id IS NULL), updated_at DESC LIMIT 1"
            ),
            {"tid": tenant_id, "cid": campaign_id, "aid": agent_id},
        )
    ).first()
    if route is not None:
        # The route's own engine: a key means another rung, or none, on the one in use (D-1097).
        tier = client_voice_tier(str(route[0]), str(route[1]))
        if tier is not None:
            return tier
    voice = (
        await session.execute(
            text("SELECT tts_voice FROM agents WHERE id = :aid"), {"aid": agent_id}
        )
    ).scalar()
    return voice_tier(voice if isinstance(voice, str) else None)


def _percentile(sorted_values: list[Decimal], share: Decimal) -> Decimal:
    """The nearest-rank percentile: always one of the values, so a billed length stays a
    whole number of 30-second steps."""
    rank = max(1, int((share * len(sorted_values)).to_integral_value(rounding=ROUND_CEILING)))
    return sorted_values[rank - 1]


def _paise(amount: Decimal) -> Decimal:
    return amount.quantize(PAISE, rounding=ROUNDING)


def price_range(
    *,
    people: int,
    tries: int,
    answered_share: Decimal,
    median_min: Decimal,
    upper_min: Decimal,
    unanswered_min: Decimal,
    inr_per_min: Decimal,
) -> tuple[Decimal, Decimal]:
    """The low and high figures, to the paisa. Pure, so the arithmetic is tested by hand."""
    miss = 1 - answered_share
    low_per_person = answered_share * median_min + miss * unanswered_min
    # With retries: expected dials are 1 + miss + miss^2 + ... (tries terms), of which
    # 1 - miss^tries are answered.
    dials = sum((miss**k for k in range(tries)), Decimal(0))
    answered = 1 - miss**tries
    high_per_person = answered * upper_min + (dials - answered) * unanswered_min
    return (
        _paise(people * low_per_person * inr_per_min),
        _paise(people * high_per_person * inr_per_min),
    )


async def estimate_campaign_cost(session: AsyncSession, campaign_id: UUID) -> CostEstimate:
    """The estimate for this campaign as its list stands now, in the caller's tenant session."""
    row = (
        await session.execute(
            text(
                "SELECT c.agent_id, c.retry_policy, c.tenant_id, "
                "  (SELECT count(*) FROM campaign_contacts cc WHERE cc.campaign_id = c.id "
                "     AND cc.status = 'pending' AND cc.included) "
                "FROM campaigns c WHERE c.id = :cid"
            ),
            {"cid": campaign_id},
        )
    ).first()
    if row is None:
        raise ProblemError.not_found("Campaign")
    agent_id, policy, tenant_id, people = UUID(str(row[0])), row[1], UUID(str(row[2])), int(row[3])
    tries = int(retry_policy_view(policy)["max_attempts"])
    tier = await _voice_tier(
        session, tenant_id=tenant_id, campaign_id=campaign_id, agent_id=agent_id
    )
    rate = next(
        (
            t.inr_per_min
            for t in await voice_tier_rates(session, tenant_id=tenant_id)
            if t.voice_tier == tier
        ),
        None,
    )
    since = datetime.now(UTC) - timedelta(days=LOOKBACK_DAYS)
    calls = (
        await session.execute(
            text(
                "SELECT status, duration_s, coalesce(ended_at, created_at) FROM calls "
                "WHERE direction = 'outbound' AND NOT trial_call AND NOT paid_test_call "
                "AND status = ANY(:ended) AND created_at >= :since "
                "ORDER BY created_at DESC LIMIT :n"
            ),
            {"ended": list(_ENDED), "since": since, "n": SAMPLE_MAX},
        )
    ).all()
    answered = sorted(
        client_billed_minutes(Decimal(max(int(c[1] or 0), 0)), at=c[2])
        for c in calls
        if c[0] == "completed"
    )
    unanswered = [
        client_billed_minutes(Decimal(max(int(c[1] or 0), 0)), at=c[2])
        for c in calls
        if c[0] != "completed"
    ]

    def result(
        unknown: Unknown | None, low: Decimal | None = None, high: Decimal | None = None
    ) -> CostEstimate:
        return CostEstimate(
            people=people,
            tries=tries,
            voice_tier=tier,
            dials_sampled=len(calls),
            answered_sampled=len(answered),
            inr_per_min=rate,
            low_inr=low,
            high_inr=high,
            unknown=unknown,
        )

    if people == 0:
        return result("no_people")
    if len(calls) < MIN_DIALS or len(answered) < MIN_ANSWERED:
        return result("too_few_calls")
    if rate is None:
        return result("no_credit")
    low, high = price_range(
        people=people,
        tries=tries,
        answered_share=Decimal(len(answered)) / Decimal(len(calls)),
        median_min=_percentile(answered, Decimal("0.5")),
        upper_min=_percentile(answered, Decimal("0.75")),
        unanswered_min=(sum(unanswered, Decimal(0)) / len(unanswered))
        if unanswered
        else Decimal(0),
        inr_per_min=rate,
    )
    return result(None, low, high)


__all__ = [
    "LOOKBACK_DAYS",
    "MIN_ANSWERED",
    "MIN_DIALS",
    "CostEstimate",
    "estimate_campaign_cost",
    "price_range",
]
