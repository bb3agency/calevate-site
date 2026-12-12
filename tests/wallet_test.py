"""The client's own prepaid wallet: the runway, the drawdown, the attempts, and the two
promises the founder made about an empty one (2 Sep 2026).

What is asserted here, and why each one is worth a test rather than a docstring:

* **Inbound is NEVER stopped by a balance.** The founder's decision, and the one this
  product loses clients over. It is asserted as a property of the dial gate itself — the
  refusal that exists is outbound-only — rather than by reading a comment that says so.
* **There is no second credit check.** `wallet_routes` asks
  `compliance.service.credits_exhausted` and publishes its answer; a managed tenant with
  an empty wallet is NOT stopped, because that gate says so.
* **The runway refuses to invent a number.** Two days of history projects nothing, and the
  screen is told which reason.
* **Double delivery credits once.** The webhook is delivered twice, then the same payment
  arrives again under the OTHER credit event, and the wallet moves exactly once.
* **RLS.** A cross-tenant read of `topup_attempts` returns zero rows.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
from apps.api.billing import payments
from apps.api.billing.gst import GST_STATUS_SENTENCE
from apps.api.billing.payment_routes import webhook_router
from apps.api.billing.rates import voice_tier_label
from apps.api.billing.service import (
    WALLET_LEVEL_EMPTY,
    WALLET_LEVEL_LOW,
    crossed_downwards,
    get_balance,
    platform_low_balance_line,
    record_entry,
)
from apps.api.billing.wallet import (
    MIN_BURN_HISTORY_DAYS,
    PENDING_GRACE_HOURS,
    TierMinutes,
    read_attempts,
    read_runway,
    read_wallet,
    record_attempt,
    settle_attempt,
    tier_minutes,
)
from apps.api.billing.wallet_routes import (
    read_payment_receipt,
    read_topup_attempts,
    read_wallet_ledger,
    read_wallet_summary,
)
from apps.api.compliance.service import check_dispatch, credits_exhausted
from apps.api.core.context import Principal
from apps.api.core.errors import ProblemError, install_error_handlers
from apps.api.core.settings import get_settings
from apps.api.db.session import tenant_session
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from tests.conftest import accept_agreements, create_org_with_receptionist
from tests.credit_lots_helpers import add_lot

pytestmark = [pytest.mark.rls]

WEBHOOK_SECRET = "whsec_wallet_test"


@pytest.fixture(autouse=True)
def _configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deployment that can verify a webhook. Orders are not created in this file — the
    intent route's own suite covers that seam."""
    settings = get_settings()
    monkeypatch.setattr(settings, "payment_provider", payments.PROVIDER)
    monkeypatch.setattr(settings, "razorpay_key_id", "rzp_test_wallet")
    monkeypatch.setattr(settings, "razorpay_webhook_secret", WEBHOOK_SECRET)


async def _tenant(plan_tier: str = "self_serve") -> UUID:
    created = await create_org_with_receptionist(
        name="Wallet Clinic",
        slug=f"wal-{uuid.uuid4().hex[:8]}",
        vertical_template="clinic",
        billing_email="owner@example.test",
        language="te-IN",
        created_by=None,
    )
    tenant_id = UUID(str(created["id"]))
    await accept_agreements(tenant_id)
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text("UPDATE organizations SET plan_tier = :tier WHERE id = :i"),
            {"tier": plan_tier, "i": tenant_id},
        )
    return tenant_id


def _principal(tenant_id: UUID, role: str = "owner") -> Principal:
    return Principal(
        realm="client",
        user_id=uuid.uuid4(),
        tenant_id=tenant_id,
        role=role,
        impersonating=False,
    )


async def _past_entry(
    tenant_id: UUID,
    *,
    delta: str,
    reason: str,
    days_ago: int,
    meta: dict[str, Any] | None = None,
) -> None:
    """Append a ledger entry dated in the PAST.

    A test that wants a runway needs a history, and there is exactly one way to give a
    wallet one: APPEND. `credit_ledger` is in `APPEND_ONLY_TABLES` and a database trigger
    refuses UPDATE outright (hard rule 4) — an earlier draft of this file back-dated rows
    with an UPDATE and was correctly refused, which is the guard doing its job on a test.

    `balance_after` is carried forward from the newest existing row, because `get_balance`
    READS the newest `balance_after` rather than summing: a fixture that wrote a wrong one
    would produce a balance no arithmetic on the visible rows explains. Callers therefore
    add history oldest-first.
    """
    async with tenant_session(tenant_id) as session:
        current = (await get_balance(session, tenant_id=tenant_id)).amount_inr
        await session.execute(
            text(
                "INSERT INTO credit_ledger (id, tenant_id, delta, reason, ref, balance_after, "
                "occurred_at, meta, created_at) VALUES (gen_random_uuid(), :t, :d, :r, NULL, "
                ":bal, now() - make_interval(days => :ago), CAST(:meta AS jsonb), now())"
            ),
            {
                "t": tenant_id,
                "d": Decimal(delta),
                "r": reason,
                "bal": current + Decimal(delta),
                "ago": days_ago,
                "meta": json.dumps(meta) if meta else None,
            },
        )


# ============================================================================
# THE FOUNDER'S DECISION: outbound stops at zero, INBOUND NEVER DOES
# ============================================================================


async def test_an_empty_wallet_stops_outbound_dialling() -> None:
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        assert await credits_exhausted(session, tenant_id=tenant_id) is True


async def test_an_empty_wallet_does_not_stop_an_inbound_agent_answering() -> None:
    """THE PROMISE THAT MATTERS, asserted against the gate rather than against a comment.

    `check_dispatch` is the ONE gate every outbound path goes through, and it is the only
    place `credits_exhausted` can refuse anything. Its refusal for an inbound agent is
    `agent_inbound_only` — "this agent only answers calls; it cannot place them" — and
    that refusal is reached BEFORE the money questions, so an inbound agent on an empty
    wallet is never told about credit at all.

    That is the shape of the guarantee: there is nothing in this product that an inbound
    CALL passes through which can consult a balance. `apps/voice-runtime` reads no billing
    state (hard rule 3 — it acks and defers), and a grep of the inbound path for a credit
    check finds nothing. So answering the phone cannot stop for an empty wallet, and this
    test fails the day someone puts a credit check in front of one.
    """
    tenant_id = await _tenant()
    agent_id = uuid.uuid4()
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                # Every compliance sentence column is NOT NULL, `disclosure_line`
                # included (the legacy bundled one, still present under hard rule 8's
                # two-step deprecation). Written out rather than copied off a seeded row
                # because this fixture needs one property no seed has: an INBOUND agent.
                "INSERT INTO agents (id, tenant_id, name, status, direction, "
                "language_primary, disclosure_line, ai_disclosure_line, "
                "recording_notice_line, caller_memory_notice_line, created_at, updated_at) "
                "VALUES (:a, :t, 'Reception', 'live', 'inbound', 'en-IN', "
                "'This is the AI assistant for Wallet Clinic. This call is being recorded.', "
                "'This is the AI assistant for Wallet Clinic.', "
                "'This call is being recorded.', "
                "'We remember what you tell us so you do not have to repeat it.', "
                "now(), now())"
            ),
            {"a": agent_id, "t": tenant_id},
        )
        decision = await check_dispatch(
            session, tenant_id=tenant_id, agent_id=agent_id, phone_e164="+919000000001"
        )
    # Refused as an OUTBOUND dial, on the grounds that it is an answering agent — never
    # on the grounds of money, and refused before the wallet is even read.
    assert decision.allowed is False
    assert decision.rule == "agent_inbound_only"
    assert decision.rule != "no_credits"


async def test_a_managed_tenant_with_an_empty_wallet_is_not_stopped() -> None:
    """The gate is tier-conditional, and the wallet screen ASKS it rather than
    re-deriving `balance <= 0` — which would stop an invoiced client over a wallet they
    never bought."""
    tenant_id = await _tenant(plan_tier="managed")
    async with tenant_session(tenant_id) as session:
        assert (await get_balance(session, tenant_id=tenant_id)).is_exhausted is True
        assert await credits_exhausted(session, tenant_id=tenant_id) is False

    summary = await read_wallet_summary(_principal(tenant_id))
    assert summary.prepaid is False
    assert summary.outbound_stopped is False
    # No runway is quoted to an account with no wallet: a minutes figure there would be a
    # number about nothing.
    assert summary.minutes_left is None


# ============================================================================
# THE RUNWAY — and its refusal to invent one
# ============================================================================


async def test_a_brand_new_wallet_says_it_has_not_watched_long_enough() -> None:
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("5000"), reason="topup")
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("-200"), reason="usage")
        balance = await get_balance(session, tenant_id=tenant_id)
        runway, _ = await read_runway(session, tenant_id=tenant_id, balance=balance)
    assert runway.basis == "too_new"
    assert runway.days is None, "a projection from two days of data is worse than none"
    assert runway.daily_burn_inr is None
    assert runway.history_days < MIN_BURN_HISTORY_DAYS


async def test_a_wallet_with_history_projects_days_and_shows_its_working() -> None:
    tenant_id = await _tenant()
    await _past_entry(tenant_id, delta="5000", reason="topup", days_ago=10)
    # ₹1,000 spent over the ten days we have been watching = ₹100/day, and ₹4,000 left.
    await _past_entry(tenant_id, delta="-1000", reason="usage", days_ago=1)
    async with tenant_session(tenant_id) as session:
        balance = await get_balance(session, tenant_id=tenant_id)
        runway, drawdown = await read_runway(session, tenant_id=tenant_id, balance=balance)
    assert runway.basis == "projected"
    assert runway.daily_burn_inr == Decimal("100")
    assert runway.days == 40
    # THE WORKING IS PUBLISHED, not just the conclusion: an owner who disagrees with
    # "40 days" can see the ₹100 a day it came from.
    assert drawdown.spent_inr == Decimal("1000")


async def test_a_wallet_that_is_spending_nothing_says_so_rather_than_forever() -> None:
    tenant_id = await _tenant()
    await _past_entry(tenant_id, delta="5000", reason="topup", days_ago=20)
    async with tenant_session(tenant_id) as session:
        balance = await get_balance(session, tenant_id=tenant_id)
        runway, _ = await read_runway(session, tenant_id=tenant_id, balance=balance)
    assert runway.basis == "no_burn"
    assert runway.days is None
    # ZERO and not None: "we watched for twenty days and you spent nothing" is a
    # measurement, and a different statement from "we could not measure".
    assert runway.daily_burn_inr == Decimal("0")


async def test_an_almost_idle_account_is_capped_rather_than_told_it_has_years() -> None:
    tenant_id = await _tenant()
    await _past_entry(tenant_id, delta="50000", reason="topup", days_ago=25)
    await _past_entry(tenant_id, delta="-3", reason="usage", days_ago=1)
    async with tenant_session(tenant_id) as session:
        balance = await get_balance(session, tenant_id=tenant_id)
        runway, _ = await read_runway(session, tenant_id=tenant_id, balance=balance)
    assert runway.beyond_horizon is True
    assert runway.days is None, "'your credit lasts until 2029' is true and useless"


async def test_an_empty_wallet_projects_nothing_and_says_it_is_empty() -> None:
    tenant_id = await _tenant()
    await _past_entry(tenant_id, delta="500", reason="topup", days_ago=20)
    await _past_entry(tenant_id, delta="-500", reason="usage", days_ago=1)
    async with tenant_session(tenant_id) as session:
        balance = await get_balance(session, tenant_id=tenant_id)
        runway, _ = await read_runway(session, tenant_id=tenant_id, balance=balance)
    assert runway.basis == "empty"
    assert runway.days is None


async def test_the_runway_is_a_pair_priced_off_the_lots_not_a_balance_over_a_rate() -> None:
    """D-547: `prepaid_minutes_left` divided ONE balance by ONE live list rate and is gone.

    A wallet is a queue of lots, each carrying the two per-minute rates its purchase was
    sold at, so the runway is one figure per voice quality summed lot by lot. The whole
    point is that a client who bought cheaply is told the runway they actually have — so
    this pins the arithmetic against the LOT's rates and against the label a client reads,
    never against `Settings.self_serve_inr_per_min`.
    """
    tenant_id = await _tenant()
    # ₹1,000 at ₹4.00 (Clear) / ₹8.00 (Studio) — deliberately NOT the list card, so a
    # regression that reached for the live rate could not accidentally agree.
    await add_lot(tenant_id, credits_inr="1000", rates=(Decimal("4"), Decimal("8")))
    async with tenant_session(tenant_id) as session:
        pair = await tier_minutes(session, tenant_id=tenant_id)
    assert [tier.voice_tier for tier in pair] == ["clear", "studio"], "both, catalogue order"
    assert [tier.minutes for tier in pair] == [250, 125]
    assert [tier.label for tier in pair] == [
        voice_tier_label("clear"),
        voice_tier_label("studio"),
    ], "the CLIENT's word for the tier travels with the figure; a vendor name never does"


async def test_the_runway_never_quotes_a_minute_the_wallet_cannot_cover() -> None:
    """Floored, never rounded: a minute quoted that is not there is discovered mid-call."""
    tenant_id = await _tenant()
    await add_lot(tenant_id, credits_inr="9.99", rates=(Decimal("5"), Decimal("7")))
    async with tenant_session(tenant_id) as session:
        pair = await tier_minutes(session, tenant_id=tenant_id)
    assert [tier.minutes for tier in pair] == [1, 1], "1.998 and 1.427 both floor to 1"


# ============================================================================
# WHERE THE MONEY WENT
# ============================================================================


async def test_a_one_off_correction_is_not_projected_as_daily_spending() -> None:
    """An operator taking back ₹3,000 of a mis-recorded payment is not ₹300 a day of
    calling: it is in what left the wallet, and not in the burn the runway divides by."""
    tenant_id = await _tenant()
    await _past_entry(tenant_id, delta="8000", reason="topup", days_ago=10)
    await _past_entry(tenant_id, delta="-3000", reason="adjustment", days_ago=5)
    await _past_entry(tenant_id, delta="-1000", reason="usage", days_ago=1)
    async with tenant_session(tenant_id) as session:
        balance = await get_balance(session, tenant_id=tenant_id)
        runway, drawdown = await read_runway(session, tenant_id=tenant_id, balance=balance)
    assert drawdown.spent_inr == Decimal("4000")
    assert runway.daily_burn_inr == Decimal("100")
    assert runway.days == 40


async def test_the_published_spending_lines_add_up_to_the_spent_total() -> None:
    """Each bucket was rounded on its own and the total from the exact sum, so two buckets
    with half a paisa each printed ₹100.01 and ₹0.01 under a total of ₹100.01."""
    from apps.api.billing.ai_quota import OVERAGE_META_KIND
    from apps.api.billing.tier_routes import _period
    from apps.api.billing.wallet_routes import _drawdown_out

    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("1000"), reason="topup")
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("-100.0050"), reason="usage")
        await record_entry(
            session,
            tenant_id=tenant_id,
            delta=Decimal("-0.0050"),
            reason="usage",
            meta={"kind": OVERAGE_META_KIND},
        )
        balance = await get_balance(session, tenant_id=tenant_id)
        _, drawdown = await read_runway(session, tenant_id=tenant_id, balance=balance)
        usage = await _period(session, tenant_id=tenant_id, period="all_time", start=None, end=None)
    wallet = _drawdown_out(drawdown)
    for out in (wallet, usage):
        parts = (out.calls_inr, out.ai_assist_inr, out.adjustments_inr, out.number_rental_inr)
        assert out.spent_inr == Decimal("100.01")
        assert sum(parts, Decimal("0")) == out.spent_inr


async def test_the_drawdown_splits_calls_from_ai_help_and_adds_up_exactly() -> None:
    from apps.api.billing.ai_quota import OVERAGE_META_KIND

    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("5000"), reason="topup")
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("-120.50"), reason="usage")
        await record_entry(
            session,
            tenant_id=tenant_id,
            delta=Decimal("-300"),
            reason="usage",
            meta={"kind": OVERAGE_META_KIND},
        )
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("-40"), reason="adjustment")
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("400"), reason="bonus")
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("-100"), reason="refund")
        balance = await get_balance(session, tenant_id=tenant_id)
        _, drawdown = await read_runway(session, tenant_id=tenant_id, balance=balance)

    assert drawdown.calls_inr == Decimal("120.50")
    assert drawdown.ai_assist_inr == Decimal("300")
    assert drawdown.adjustments_inr == Decimal("40")
    # THE TOTAL IS THE SUM OF THE ROWS BENEATH IT, by construction rather than by a second
    # aggregate that can round differently from its own parts.
    assert drawdown.spent_inr == drawdown.calls_inr + drawdown.ai_assist_inr + (
        drawdown.adjustments_inr
    )
    assert drawdown.added_inr == Decimal("5400")
    assert drawdown.refunded_inr == Decimal("100")


# ============================================================================
# THE LOW-BALANCE WARNING — a CROSSING, not a state
# ============================================================================


def test_only_the_entry_that_crosses_the_line_warns() -> None:
    low = platform_low_balance_line()
    assert crossed_downwards(low + Decimal("50"), low - Decimal("50")) == WALLET_LEVEL_LOW
    # Already below the line: a second charge on an already-low wallet says nothing, which
    # is what makes "warn once per episode" need no stored flag.
    assert crossed_downwards(low - Decimal("50"), low - Decimal("60")) is None
    # Falling to zero is the more severe crossing and wins even though it crosses both.
    assert crossed_downwards(low + Decimal("50"), Decimal("0")) == WALLET_LEVEL_EMPTY
    assert crossed_downwards(Decimal("-5"), Decimal("-9")) is None, "already empty"
    # Money going UP never warns.
    assert crossed_downwards(Decimal("0"), Decimal("5000")) is None


async def test_a_charge_that_empties_the_wallet_publishes_one_warning() -> None:
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("5000"), reason="topup")
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("-4900"), reason="usage")
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("-100"), reason="usage")
        # A fourth movement, still below zero: no second warning.
        await record_entry(
            session,
            tenant_id=tenant_id,
            delta=Decimal("-10"),
            reason="usage",
            allow_negative=True,
        )
        rows = (
            await session.execute(
                text(
                    "SELECT payload->>'level' FROM outbox_messages "
                    "WHERE job = 'notify_low_balance' AND payload->>'tenant_id' = :t "
                    "ORDER BY created_at"
                ),
                {"t": str(tenant_id)},
            )
        ).all()
    assert [str(r[0]) for r in rows] == [WALLET_LEVEL_LOW, WALLET_LEVEL_EMPTY]


async def test_the_warning_carries_the_balance_as_digits_not_a_json_number() -> None:
    """Hard rule 7 across JSONB: a rupee amount that crossed as a JSON number would be a
    binary double by the time the email renders it."""
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("300"), reason="topup")
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("-150.10"), reason="usage")
        payload = (
            await session.execute(
                text(
                    "SELECT payload FROM outbox_messages WHERE job = 'notify_low_balance' "
                    "AND payload->>'tenant_id' = :t"
                ),
                {"t": str(tenant_id)},
            )
        ).scalar()
    body = payload if isinstance(payload, dict) else json.loads(str(payload))
    assert isinstance(body["balance_inr"], str)
    assert Decimal(body["balance_inr"]) == Decimal("149.90")


def test_the_warning_email_says_what_has_actually_stopped_and_what_callers_hear() -> None:
    """⚠ **THIS TEST USED TO REQUIRE THE OPPOSITE FIRST SENTENCE.** It asserted that the
    empty-wallet mail opened with the reassurance "people who call your business still get
    through", because a clinic owner reading "your credit has run out" at 8pm would wrongly
    conclude their phone had stopped being answered.

    Since 8 Sep 2026 that conclusion is right, so the reassurance would be the most
    expensive false statement this product can make — the owner reads it, does nothing, and
    their callers are turned away all night. The mail now leads with what has happened and
    then answers the question the owner will be asked within the hour: what their own
    customers hear."""
    from apps.workers.wallet_alerts import compose

    email = compose(
        level=WALLET_LEVEL_EMPTY,
        balance_inr=Decimal("0"),
        minutes_left=(),
        business="Sri Clinic",
        slug="clinic",
    )
    body = email.text
    assert "still get through" not in body
    assert body.startswith("Your calls have stopped\n\n")
    first = body.split("\n\n")[1]
    assert "your calls have stopped" in first.lower()
    assert "incoming" in first
    assert "gives no reason and says nothing about your account" in body, (
        "the owner is not told what their callers hear, which is the reputational half"
    )
    assert "/c/clinic/credits" in body
    # No internals vocabulary anywhere in a client-facing sentence.
    for banned in ("self_serve", "tenant", "ledger", "no_credits", "outbound_stopped"):
        assert banned not in body


def test_the_low_balance_mail_quotes_minutes_per_voice_quality_in_the_clients_words() -> None:
    """D-547. "About N more minutes" is not answerable without saying on WHICH voice.

    The mail used to divide one balance by one live list rate, so it fired with a figure
    that was wrong for every client who bought at a rate the card no longer offers — and
    wrong in the direction that stops their calling sooner than they planned for. It now
    quotes the pair the credits screen it links to renders, and it quotes them in the
    CLIENT's words: no vendor name has ever appeared on a client surface and this email is
    not where the first one arrives.
    """
    from apps.workers.wallet_alerts import compose

    email = compose(
        level=WALLET_LEVEL_LOW,
        balance_inr=Decimal("150.00"),
        business="Sri Clinic",
        minutes_left=(
            TierMinutes(voice_tier="clear", label=voice_tier_label("clear"), minutes=620),
            TierMinutes(voice_tier="studio", label=voice_tier_label("studio"), minutes=430),
        ),
        slug="clinic",
    )
    body = email.text
    assert "620 more minutes of calling on " + voice_tier_label("clear") in body
    assert "or 430 on " + voice_tier_label("studio") in body
    for vendor in ("sarvam", "cartesia", "Sarvam", "Cartesia"):
        assert vendor not in body, "a client reads the tier LABEL, never the vendor"


def test_a_low_balance_mail_promises_nothing_rather_than_zero_minutes() -> None:
    """A LOW warning quotes a balance the client still holds. "You have ₹150" followed by
    "about 0 more minutes" is a contradiction they cannot act on — it means the lots could
    not answer, not that the money buys nothing."""
    from apps.workers.wallet_alerts import compose

    email = compose(
        level=WALLET_LEVEL_LOW,
        balance_inr=Decimal("150.00"),
        business="Sri Clinic",
        minutes_left=(
            TierMinutes(voice_tier="clear", label=voice_tier_label("clear"), minutes=0),
            TierMinutes(voice_tier="studio", label=voice_tier_label("studio"), minutes=0),
        ),
        slug="clinic",
    )
    body = email.text
    assert "more minutes" not in body
    assert "₹150" in body
    assert email.subject == "Your calling credit is low: ₹150 left"


# ============================================================================
# TOP-UP ATTEMPTS — the rows a ledger cannot hold
# ============================================================================


async def test_an_attempt_is_recorded_once_per_receipt_and_learns_its_order_id() -> None:
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        await record_attempt(
            session,
            tenant_id=tenant_id,
            receipt="rcpt-1",
            amount_inr=Decimal("2500"),
            provider_order_id=None,
            pack_id="starter",
        )
        # The same receipt again — one row, and it gains the order id it did not have.
        await record_attempt(
            session,
            tenant_id=tenant_id,
            receipt="rcpt-1",
            amount_inr=Decimal("2500"),
            provider_order_id="order_abc",
            pack_id="starter",
        )
        rows = await read_attempts(session, tenant_id=tenant_id)
    assert len(rows) == 1
    assert rows[0].provider_order_id == "order_abc"
    assert rows[0].outcome == "settling"
    assert rows[0].amount_inr == Decimal("2500.0000")


async def test_an_unanswered_attempt_becomes_unfinished_only_after_the_grace_window() -> None:
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        await record_attempt(
            session,
            tenant_id=tenant_id,
            receipt="rcpt-old",
            amount_inr=Decimal("500"),
            provider_order_id="order_old",
            pack_id=None,
        )
        later = datetime.now(UTC) + timedelta(hours=PENDING_GRACE_HOURS + 1)
        aged = await read_attempts(session, tenant_id=tenant_id, now=later)
        fresh = await read_attempts(session, tenant_id=tenant_id)
    assert aged[0].outcome == "unfinished"
    assert fresh[0].outcome == "settling"


async def test_a_captured_attempt_can_never_be_relabelled_failed() -> None:
    """Razorpay's in-modal retry means a `payment.failed` for one card can be followed by
    a success on the SAME order — and, redelivered, can arrive after it."""
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        await record_attempt(
            session,
            tenant_id=tenant_id,
            receipt="rcpt-retry",
            amount_inr=Decimal("1000"),
            provider_order_id="order_retry",
            pack_id=None,
        )
        await settle_attempt(
            session,
            tenant_id=tenant_id,
            order_id="order_retry",
            payment_id="pay_ok",
            status="captured",
        )
        await settle_attempt(
            session,
            tenant_id=tenant_id,
            order_id="order_retry",
            payment_id="pay_bad",
            status="failed",
        )
        rows = await read_attempts(session, tenant_id=tenant_id)
    assert rows[0].outcome == "captured"
    assert rows[0].provider_payment_id == "pay_ok"


async def test_an_attempt_for_an_order_we_never_recorded_is_not_an_error() -> None:
    """A payment made outside our checkout, or an order created before this table
    existed. The wallet is credited by the ledger either way."""
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        await settle_attempt(
            session,
            tenant_id=tenant_id,
            order_id="order_unknown",
            payment_id="pay_x",
            status="captured",
        )
        assert await read_attempts(session, tenant_id=tenant_id) == []


async def test_topup_attempts_are_invisible_across_tenants() -> None:
    """Hard rule 1: a cross-tenant read returns ZERO rows, and a cross-tenant WRITE is
    refused by the FORCEd policy rather than by anything this code does."""
    owner = await _tenant()
    stranger = await _tenant()
    async with tenant_session(owner) as session:
        await record_attempt(
            session,
            tenant_id=owner,
            receipt="rcpt-private",
            amount_inr=Decimal("900"),
            provider_order_id="order_private",
            pack_id=None,
        )
    async with tenant_session(stranger) as session:
        assert await read_attempts(session, tenant_id=owner) == []
        rows = (await session.execute(text("SELECT id FROM topup_attempts")),)[0].all()
        assert rows == []
    with pytest.raises(DBAPIError):
        async with tenant_session(stranger) as session:
            await record_attempt(
                session,
                tenant_id=owner,
                receipt="rcpt-forged",
                amount_inr=Decimal("1"),
                provider_order_id=None,
                pack_id=None,
            )


# ============================================================================
# IDEMPOTENCY UNDER DOUBLE DELIVERY — the one that is about money
# ============================================================================


def _app() -> FastAPI:
    application = FastAPI()
    install_error_handlers(application)
    application.include_router(webhook_router)
    return application


def _signed(body: dict[str, Any]) -> tuple[bytes, dict[str, str]]:
    raw = json.dumps(body, separators=(",", ":")).encode()
    signature = hmac.new(WEBHOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return raw, {payments.SIGNATURE_HEADER: signature, "Content-Type": "application/json"}


def _envelope(*, event: str, payment_id: str, order_id: str, tenant_id: UUID) -> dict[str, Any]:
    return {
        "event": event,
        "payload": {
            "payment": {
                "entity": {
                    "id": payment_id,
                    "order_id": order_id,
                    "amount": 250000,
                    "currency": "INR",
                    "status": "captured",
                    "notes": {payments.NOTES_TENANT_KEY: str(tenant_id)},
                }
            }
        },
    }


async def test_the_same_payment_credits_once_however_many_times_it_is_delivered() -> None:
    """THE MONEY TEST, and it is deliberately not a docstring.

    Four deliveries of one payment: `payment.captured` twice (a plain redelivery, which
    the inbox catches) and `order.paid` twice (a DIFFERENT event carrying the SAME payment
    entity, which claims its own inbox row and is therefore caught only by the ledger's
    `ref` under the per-tenant credit lock). The wallet must move exactly ₹2,500, once.
    """
    tenant_id = await _tenant()
    payment_id = f"pay_{uuid.uuid4().hex[:12]}"
    order_id = f"order_{uuid.uuid4().hex[:10]}"

    async with tenant_session(tenant_id) as session:
        await record_attempt(
            session,
            tenant_id=tenant_id,
            receipt="rcpt-double",
            amount_inr=Decimal("2500"),
            provider_order_id=order_id,
            pack_id=None,
        )

    statuses: list[str] = []
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://api") as client:
        for event in ("payment.captured", "payment.captured", "order.paid", "order.paid"):
            raw, headers = _signed(
                _envelope(
                    event=event, payment_id=payment_id, order_id=order_id, tenant_id=tenant_id
                )
            )
            response = await client.post("/hooks/v1/razorpay", content=raw, headers=headers)
            assert response.status_code == 200, response.text
            statuses.append(str(response.json()["status"]))

    # The first delivery credits; every later one — same event or the sibling one — reports
    # a duplicate rather than moving money.
    assert statuses[0] == "credited"
    assert statuses[1:] == ["duplicate", "duplicate", "duplicate"]

    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT delta FROM credit_ledger WHERE tenant_id = :t AND ref = :r "
                    "AND reason = 'topup'"
                ),
                {"t": tenant_id, "r": payment_id},
            )
        ).all()
        balance = await get_balance(session, tenant_id=tenant_id)
        attempts = await read_attempts(session, tenant_id=tenant_id)

    assert len(rows) == 1, "one payment, one ledger row, whatever the delivery pattern"
    assert balance.amount_inr == Decimal("2500.0000")
    # And the client's screen learned about it in the same transaction as the credit.
    assert attempts[0].outcome == "captured"
    assert attempts[0].provider_payment_id == payment_id


async def test_a_payment_that_only_ever_arrives_by_webhook_still_credits() -> None:
    """THE BROWSER CALLBACK IS NOT THE SOURCE OF TRUTH. Nobody confirms anything here —
    no `/topups/callback` is posted, exactly as when a client closes the tab after paying
    — and the wallet moves anyway."""
    tenant_id = await _tenant()
    payment_id = f"pay_{uuid.uuid4().hex[:12]}"
    raw, headers = _signed(
        _envelope(
            event="payment.captured",
            payment_id=payment_id,
            order_id="order_tabclosed",
            tenant_id=tenant_id,
        )
    )
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://api") as client:
        response = await client.post("/hooks/v1/razorpay", content=raw, headers=headers)
    assert response.json()["status"] == "credited"
    async with tenant_session(tenant_id) as session:
        assert (await get_balance(session, tenant_id=tenant_id)).amount_inr == Decimal("2500.0000")


async def test_a_failed_payment_marks_the_attempt_and_moves_no_money() -> None:
    tenant_id = await _tenant()
    order_id = f"order_{uuid.uuid4().hex[:10]}"
    async with tenant_session(tenant_id) as session:
        await record_attempt(
            session,
            tenant_id=tenant_id,
            receipt="rcpt-declined",
            amount_inr=Decimal("2500"),
            provider_order_id=order_id,
            pack_id=None,
        )
    raw, headers = _signed(
        {
            "event": "payment.failed",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_declined",
                        "order_id": order_id,
                        "error_code": "BAD_REQUEST_ERROR",
                        "notes": {payments.NOTES_TENANT_KEY: str(tenant_id)},
                    }
                }
            },
        }
    )
    async with AsyncClient(transport=ASGITransport(app=_app()), base_url="http://api") as client:
        response = await client.post("/hooks/v1/razorpay", content=raw, headers=headers)
    assert response.json()["status"] == "failed"
    async with tenant_session(tenant_id) as session:
        attempts = await read_attempts(session, tenant_id=tenant_id)
        balance = await get_balance(session, tenant_id=tenant_id)
    # THE WHOLE POINT: a declined card has no ledger entry, and without this row the
    # client comes back to a screen indistinguishable from one they never touched.
    assert attempts[0].outcome == "failed"
    assert balance.amount_inr == Decimal("0")


# ============================================================================
# THE ROUTES
# ============================================================================


async def test_the_wallet_route_publishes_the_gate_s_verdict_and_the_working() -> None:
    tenant_id = await _tenant()
    await _past_entry(tenant_id, delta="5000", reason="topup", days_ago=10)
    await _past_entry(tenant_id, delta="-1000", reason="usage", days_ago=1)

    out = await read_wallet_summary(_principal(tenant_id))
    assert out.prepaid is True
    assert out.outbound_stopped is False
    assert out.balance_inr == Decimal("4000.00")
    assert out.is_low is False
    assert out.runway.basis == "projected"
    assert out.runway.days == 40
    assert out.drawdown.spent_inr == Decimal("1000.00")
    # The constants the projection was made under travel with it, so the screen can say
    # "over the last 30 days" without a second copy of the number.
    assert out.runway.window_days == 30
    assert out.runway.min_history_days == MIN_BURN_HISTORY_DAYS


async def test_the_ledger_route_pairs_every_payment_row_with_its_payment() -> None:
    tenant_id = await _tenant()
    payment_id = f"pay_{uuid.uuid4().hex[:12]}"
    async with tenant_session(tenant_id) as session:
        await payments.credit_captured_payment(
            session,
            payment=payments.CapturedPayment(
                payment_id=payment_id,
                tenant_id=tenant_id,
                amount_inr=Decimal("2500"),
                currency="INR",
            ),
        )
        await record_entry(session, tenant_id=tenant_id, delta=Decimal("-40"), reason="usage")

    ledger = await read_wallet_ledger(_principal(tenant_id))
    # Newest first.
    assert [e.reason for e in ledger.entries] == ["usage", "topup"]
    assert ledger.entries[0].payment_ref is None
    assert ledger.entries[1].payment_ref == payment_id
    assert [p.payment_ref for p in ledger.payments] == [payment_id]
    assert ledger.payments[0].credited_inr == Decimal("2500.00")


async def test_a_receipt_is_a_receipt_and_never_calls_itself_a_tax_invoice() -> None:
    tenant_id = await _tenant()
    payment_id = f"pay_{uuid.uuid4().hex[:12]}"
    async with tenant_session(tenant_id) as session:
        await payments.credit_captured_payment(
            session,
            payment=payments.CapturedPayment(
                payment_id=payment_id,
                tenant_id=tenant_id,
                amount_inr=Decimal("2500"),
                currency="INR",
            ),
        )
    receipt = await read_payment_receipt(payment_id, _principal(tenant_id))
    assert receipt.document_type == "receipt"
    assert receipt.amount_inr == Decimal("2500.00")
    # The one GST sentence every client surface uses (D-659), and nothing that names a
    # rate or a setting.
    assert GST_STATUS_SENTENCE in receipt.note
    assert "GST_" not in receipt.note and "%" not in receipt.note


async def test_a_receipt_for_another_organizations_payment_is_a_404() -> None:
    owner = await _tenant()
    stranger = await _tenant()
    payment_id = f"pay_{uuid.uuid4().hex[:12]}"
    async with tenant_session(owner) as session:
        await payments.credit_captured_payment(
            session,
            payment=payments.CapturedPayment(
                payment_id=payment_id,
                tenant_id=owner,
                amount_inr=Decimal("2500"),
                currency="INR",
            ),
        )
    with pytest.raises(ProblemError):
        await read_payment_receipt(payment_id, _principal(stranger))


async def test_the_attempts_route_publishes_no_provider_identifier() -> None:
    """The client sees OUR reference and nothing of the provider's.

    Two reasons, and the second is the one worth a test: there is nothing a client can
    safely do with an order id, and publishing one would invite a second control that
    reopens a payment window — while `POST /v1/billing/topups/intent` is already the one
    place a payment starts. Two controls that both mint an order is how a client ends up
    with two orders for one top-up.
    """
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        await record_attempt(
            session,
            tenant_id=tenant_id,
            receipt="rcpt-live",
            amount_inr=Decimal("2500"),
            provider_order_id="order_live",
            pack_id=None,
        )
    rows = await read_topup_attempts(_principal(tenant_id))
    published = rows[0].model_dump()
    assert published["receipt"] == "rcpt-live"
    assert "order_live" not in str(published)
    assert set(published) == {
        "id",
        "receipt",
        "amount_inr",
        "pack_id",
        "outcome",
        "started_at",
    }


async def test_staff_may_see_the_wallet_so_a_stopped_dialler_has_its_explanation() -> None:
    """The founder's decision: everyone sees the balance and the ledger, only the owner
    buys. Asserted on the permission tables, which is where the two halves are decided."""
    from apps.api.core.rbac import MUTATING_PERMISSIONS, ROLE_PERMISSIONS

    assert "wallet:read" in ROLE_PERMISSIONS["staff"]
    assert "billing:read" not in ROLE_PERMISSIONS["staff"]
    assert "org:manage" not in ROLE_PERMISSIONS["staff"], "staff may not buy"
    # A READ, so a D-22 view-as operator keeps it — and the purchase, which is
    # `org:manage`, they correctly do not.
    assert "wallet:read" not in MUTATING_PERMISSIONS
    assert "org:manage" in MUTATING_PERMISSIONS


async def test_read_wallet_takes_the_verdicts_it_is_given() -> None:
    """The module cannot decide dialling for itself: both verdicts are arguments."""
    tenant_id = await _tenant()
    async with tenant_session(tenant_id) as session:
        summary = await read_wallet(
            session,
            tenant_id=tenant_id,
            prepaid=True,
            outbound_stopped=True,
        )
    assert summary.outbound_stopped is True
    assert summary.prepaid is True
