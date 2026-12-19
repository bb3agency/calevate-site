"""Self-serve top-ups: the order intent (client realm), the payment webhook (machine) and
the PUBLIC rate card (nobody).

Three surfaces, three routers, because they have nothing in common but the money:

- `router` — `POST /v1/billing/topups/intent`. A client-realm owner says "I want to
  add ₹2,500"; we price it, bind it to their tenant and hand back what a checkout
  needs. Authenticated, permissioned, load-sheddable.
- `webhook_router` — `POST /hooks/v1/razorpay`. The provider says "that payment was
  captured"; we credit the wallet. Under `/hooks` because it shares the webhook
  doctrine with `ingest/routes.py`: never load-shed (a
  payment landing during degraded mode is still a payment), authenticated by a
  signature rather than a session, inbox-deduped, and idempotent on the provider's own
  identifier.
- `public_router` — `GET /v1/public/rate-card`. The marketing site says "what does a
  minute cost, and what does a pack bring it down to"; we answer with the SAME priced
  catalogue the authenticated `/packs` read returns, built by the same function, with no
  session, no tenant and nothing else in the body. It exists because the site had no
  honest way to know these numbers: `/packs` requires a principal the site does not
  hold, and the alternative — typing the ladder into the web — is the drift
  `apps/web/src/lib/roi.ts` used to apologise for in its own comment. One builder
  (`rate_card_out`) serves both routes so a ladder change moves the site, the console
  and the margin guard together or fails CI. Declared in `rbac.PUBLIC_PREFIXES` and in
  `scripts/check_public_routes.UNAUTHENTICATED_ROUTES`, its own `public_read` rate
  profile, and a `Cache-Control` that lets the edge and the site's server hold it for a
  minute. ⚠ **THAT WINDOW USED TO BE JUSTIFIED BY THE LIST RATE BEING A LIVE CONSOLE
  SETTING, AND IT IS NOT ONE ANY MORE (D-547).** Every rate on this card now comes from
  the STATIC catalogue — six packs x two voices — so the body changes only on a deploy,
  and a minute is simply a cheap cache of a constant. `self_serve_inr_per_min` survives as
  a readable setting and as `SELF_SERVE_PER_MIN`'s dated row (plan §10); it no longer
  prices anything on this card, which is why `list_rate_inr_per_min` below is the
  `starter` pack's Clear rate rather than the setting.

**The provider contract is documented, not guessed (D-699).** Every wire fact the routes rely
on was read from Razorpay's docs on 9 Oct 2026 and is cited in `billing/payments.py`; the
webhook's per-event work lives in `billing/payment_events.py`. A deployment without the API
secret still answers `provider_order_pending: true` through the named state `no_api_secret`.

A third surface, small and deliberate:

- `GET /v1/billing/topups/capability` — what this deployment can do about money, asked
  BEFORE the click. D-75's shape (`KycRecordOut.number_purchase_available`): the
  capability is a RENDERING HINT and never the check, so the intent route stays the
  authority and a stale hint costs a refusal rather than a payment. Without it the top-up
  form on `/c/{slug}/usage` offers a control that this deployment's default configuration
  refuses every single time — §52's "loading is a skeleton, failure is a refusal" applied
  one step earlier, to a control that should not have been offered at all.

Permissions. The intent is `org:manage`: spending the client's money is not a read,
and `org:manage` is already in `MUTATING_PERMISSIONS`, so an impersonating admin (D-22)
cannot start a payment on a client's behalf. There is no `billing:write` in the
registry and inventing one for a single route was not worth it — the same call
`credit_routes.py` made in the other direction.

NOT mounted here — the integrator wires both routers into `main.py`.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Annotated, Any, Final, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from pydantic import Field, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.admin.service import tenant_exists
from apps.api.agents.hosted_voices import rungs_awaiting_setup
from apps.api.agents.studio_voices import studio_open_to
from apps.api.billing.credit_expiry import (
    credit_expiry_months,
    credit_expiry_months_for,
    expires_at_for,
)
from apps.api.billing.credit_packs import (
    CreditPack,
    pack_by_id,
    pack_talk_time_minutes,
)
from apps.api.billing.display import display_inr
from apps.api.billing.engine_minutes import (
    BAND_SOLD_ENGINES,
    attested_rate_keys,
    client_rungs,
    own_voice_rate_key,
)
from apps.api.billing.list_rates import card_at, card_with_rates, pending_cards
from apps.api.billing.payment_events import (
    UNATTRIBUTED_CODE,
    UNKNOWN_TENANT_CODE,
    EventResult,
    EventStatus,
    apply_captured,
    apply_dispute,
    apply_payment_state,
    apply_refund_created,
    apply_refund_failed,
    apply_refund_processed,
    apply_token,
)
from apps.api.billing.payment_objects import TOPUP, record_route, route_for
from apps.api.billing.payments import (
    AUTHORIZED_EVENT,
    CREDIT_EVENTS,
    DISPUTE_EVENTS,
    EVENT_ID_HEADER,
    NOTES_PACK_KEY,
    NOTES_TENANT_KEY,
    PAYMENT_FAILED_EVENT,
    PROVIDER,
    REFUND_CREATED_EVENT,
    REFUND_FAILED_EVENT,
    REFUND_MAY_HAVE_MOVED_CODES,
    REFUND_PROCESSED_EVENT,
    REFUND_PROCESSING_DAYS,
    REFUND_REJECTED_CODE,
    SIGNATURE_HEADER,
    SUPPORTED_CURRENCY,
    TOKEN_EVENTS,
    RefundEvent,
    bind_refund_claim,
    claim_refund,
    credit_refund,
    event_name,
    failed_payment_summary,
    find_topup,
    inr_to_paise,
    issue_refund,
    payment_capability,
    payments_not_configured,
    razorpay_api_secret,
    razorpay_orders,
    release_refund_claim,
    topup_receipt,
    verify_checkout_signature,
    verify_signature,
)
from apps.api.billing.platform_fee import fee_switch
from apps.api.billing.rates import (
    CLIENT_PULSE_SECONDS,
    MONEY_Q,
    PREMIUM_VOICE_TIER,
    PREPAID_TIERS,
    ROUNDING,
    VALUE_VOICE_TIER,
    VOICE_TIERS,
    VoiceTier,
    voice_tier_label,
)
from apps.api.billing.refund_hold import claim_hold_key, open_refund_hold
from apps.api.billing.service import plan_tier_of, refuse_json_float, to_paise
from apps.api.billing.topup_band import topup_max_inr, topup_min_inr
from apps.api.billing.wallet import attempt_paid, record_attempt
from apps.api.campaigns.number_pricing import attested_price_inr
from apps.api.compliance.audit import write_audit
from apps.api.core.alerting import alert
from apps.api.core.auth import client_request_ip, requires
from apps.api.core.context import Principal
from apps.api.core.deps import global_db
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.queue import enqueue, job_id_for
from apps.api.core.rbac import permission_meta
from apps.api.core.schemas import Strict
from apps.api.core.settings import get_settings
from apps.api.core.stepup import StepUpGate
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.ops.secret_service import replaced_values
from apps.api.reliability.hook_health import (
    SELF_TEST_EVENT,
    note_received,
    note_refused,
    refuse_unsigned,
)
from apps.api.reliability.service import (
    body_hash,
    claim_idempotency,
    complete_idempotency,
    fail_idempotency,
    scope_key,
)

log = get_logger(__name__)

router = APIRouter(prefix="/v1/billing/topups", tags=["billing"])
webhook_router = APIRouter(prefix="/hooks/v1", tags=["billing-webhooks"])
# The world's read of the rate card. `/v1/public/` is the prefix the RBAC registry skips
# for it (`core/rbac.PUBLIC_PREFIXES`), and the trailing slash there keeps the exemption
# to this surface. NOT mounted here; the integrator wires it into `main.py`.
public_router = APIRouter(prefix="/v1/public", tags=["public"])

#: How long a rate-card response may be served from a cache — the edge's, a proxy's or
#: the marketing site's own server — before it is re-read. `self_serve_inr_per_min` is
#: `applies: live` (`core/platform_config.py`), so a change from the console is what the
#: site shows once the window lapses; 60s is the longest an operator's correction may lag
#: on a public page and the shortest that turns a burst of page views into one API read.
#: `public` because the body carries nothing about the caller: it is five constants and
#: one live setting, identical for everyone, so a shared cache serving it to the next
#: reader serves them exactly what their own request would have produced.
RATE_CARD_CACHE_CONTROL: Final[str] = "public, max-age=60"
# Refunds are an OPS action against a tenant, not a client-realm one — a client cannot
# refund their own top-up. Mirrors `credit_routes.py`'s admin credits router prefix so the
# two operator money surfaces sit together. NOT mounted here; the integrator wires it into
# `main.py` alongside `credits_admin_router`.
refund_router = APIRouter(prefix="/v1/admin/tenants/{tenant_id}/refunds", tags=["admin"])

# Annotated dependency rather than `Depends()` in a default: this file is not
# `routes.py`, so it is not covered by the B008 per-file ignore.
#: The session the rate card is read on. `global_db` and not a tenant session, because
#: `platform_list_rates` carries no `tenant_id` (it is one published price for the whole
#: self-serve motion) and the PUBLIC route has no tenant to scope to in the first place.
RateCardSession = Annotated[AsyncSession, Depends(global_db)]
TopUpWrite = Annotated[Principal, Depends(requires("org:manage", realm="client"))]
# The READ is a genuinely different permission, never the write's reused: D-22 forbids a
# GET requiring `org:manage`, and `billing:read` is what the surrounding usage screen
# already requires, so the two cannot disagree about who may see them.
TopUpRead = Annotated[Principal, Depends(requires("billing:read", realm="client"))]
# Issuing a refund is the same class of privileged, tenant-scoped ops write as an admin
# credit adjustment (`credit_routes.CreditsWrite`), so it takes the SAME permission — one
# vocabulary for "an operator may move this client's money".
RefundWrite = Annotated[Principal, Depends(requires("admin:tenants", realm="admin"))]

#: Refusals that ALREADY alerted where they were raised, so the guard in `razorpay_webhook`
#: does not fire a second alarm for one delivery. `payment_events` alerts
#: `razorpay_unknown_tenant` before raising it, and that sentence names the case better
#: than a general "we could not apply this" could.
_SELF_ALERTING_REFUSALS: Final = frozenset({UNKNOWN_TENANT_CODE})
#: A signed event naming no account of ours (`payments.extract_captured_payment`,
#: `payments.extract_refund`): acknowledged with an alarm, never refused.
UNATTRIBUTED_PAYMENT_CODE: Final = UNATTRIBUTED_CODE
#: Refusals about what the event SAYS, which every redelivery says again. A payer sets a
#: payment's notes in their own browser, so one payment naming another account would otherwise
#: fail for 24 hours and take the webhook, and every client's payments, down with it. An event
#: whose SHAPE we cannot read is still refused: that is our bug, and a fix inside the 24 hours
#: receives the retry.
_REFUSED_FOR_GOOD: Final = frozenset(
    {
        "payment_order_mismatch",
        "payment_currency_unsupported",
        "payment_amount_conflict",
        "refund_amount_conflict",
        "platform_fee_unmatched",
        "platform_fee_amount_mismatch",
        "platform_fee_reference_used",
    }
)
#: Every refusal the receiver acknowledges with 200 `unattributed` after its alarm.
_ACKNOWLEDGED_REFUSALS: Final = (
    frozenset({UNATTRIBUTED_PAYMENT_CODE, UNKNOWN_TENANT_CODE}) | _REFUSED_FOR_GOOD
)

#: How long a replaced webhook secret still explains a signature. Razorpay retries an event
#: for 24 hours and signs each retry with the secret the event was created under
#: (razorpay.com/docs/webhooks/validate-test and /best-practices, read 19 Dec 2026).
REPLACED_SECRET_WINDOW: Final = timedelta(hours=25)
#: `workers/razorpay_jobs.reconcile_razorpay`.
RECONCILE_JOB: Final = "reconcile_razorpay"
#: One reconciliation answers every old-secret retry that arrives within this long.
_RECONCILE_BUCKET_S: Final = 300
#: How long the replaced secrets read for one bad signature serve the next: a stranger's
#: forged deliveries must not each cost a database read and a decryption.
_REPLACED_CACHE_S: Final = 60.0
_replaced_cache: tuple[float, tuple[str, ...]] | None = None

# The route this intent claims its idempotency key under. A literal, matching the
# `crm/routes.py` convention of naming the templated path rather than the resolved one.
INTENT_ROUTE = "/v1/billing/topups/intent"

# Only the prepaid motion has a wallet. A managed client is invoiced against their
# retainer (billing/service.py), so letting them top up would be charging twice.
#
# THE TUPLE COMES FROM `billing/rates.py`, and this line used to restate it. Its own
# comment there says a tier added to one branch and not the others is "a wallet that stops
# draining"; a private copy here made the TOP-UP ROUTE — the one place money enters the
# wallet at all — invisible to that promise. Imported, so the gate on paying in and the
# gate on drawing down cannot come to disagree about who is prepaid.


class TopUpIntentIn(Strict):
    # A top-up is EITHER a pack (`pack_id`, amount derived from the catalogue) OR a
    # free-form amount, never both and never neither — the model validator below enforces
    # exactly one. `amount_inr` is optional so a pack request need not restate a price it
    # does not set; a pack amount the client sent could disagree with the catalogue, and the
    # catalogue is the authority.
    #
    # max_digits/decimal_places mirror the column: MONEY is NUMERIC(12,4), and anything
    # finer than a paisa is a typo.
    amount_inr: Decimal | None = Field(default=None, max_digits=10, decimal_places=2)
    #: A catalogue pack id (`billing/credit_packs.PACK_CATALOGUE`). When set, the amount and
    #: the volume bonus come from the catalogue and the client's own amount is ignored.
    pack_id: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("amount_inr", mode="before")
    @classmethod
    def _never_a_float(cls, value: Any) -> Any:
        """Hard rule 7 at the boundary, identical to the manual top-up route: `2500.10`
        as a JSON number has already been through a binary float by the time we see it."""
        return refuse_json_float(value)

    @model_validator(mode="after")
    def _exactly_one_source(self) -> TopUpIntentIn:
        """A top-up is priced by a pack or by an amount, and confusing the two is a client
        error worth a 422 rather than a silent pick: sending both invites "which won", and
        sending neither is a request with no price at all."""
        if (self.pack_id is None) == (self.amount_inr is None):
            raise ValueError("send exactly one of pack_id or amount_inr")
        return self


class TopUpIntentOut(Strict):
    tenant_id: UUID
    # Ours, opaque, and carried through the provider so a payment can be traced back
    # to the click that started it. It is NOT the idempotency key — the payment id is.
    receipt: str
    amount_inr: Decimal
    # The provider's unit is an integer count of paise. Published as an integer so the
    # frontend never does this conversion (and never does it in floating point).
    amount_paise: int
    currency: Literal["INR"]
    # What the checkout must attach to the order. The webhook resolves the tenant from
    # exactly this, so it is not decoration.
    notes: dict[str, str]
    key_id: str
    # The provider's order id, or null when this deployment could not create one.
    #
    # NO DEFAULT ON EITHER FIELD, and that is load-bearing rather than tidy: a Pydantic
    # field with a default generates an OPTIONAL property in the TypeScript client, and
    # the console must be able to tell "there is no order" from "the server did not say".
    # This repository has been bitten by that four times. `str | None` with no default is
    # a REQUIRED `string | null` in the generated types.
    provider_order_id: str | None
    # True = there is no order and one is still owed. Never inverted from a local
    # condition — it is `not capability.creates_orders`, and the capability is the one
    # place that knows whether the adapter AND the credential are both present.
    provider_order_pending: bool
    # The pack this intent priced, or null for a free-form top-up. NO default, for the
    # reason `provider_order_id` carries one: `null` (not a pack) must be distinguishable
    # from "the server did not say" in the generated types. Echoed so the checkout carries
    # the pack through to the order notes, which is what the receiver reads to grant the bonus.
    pack_id: str | None


class TopUpCapabilityOut(Strict):
    """What this deployment can do about money, asked before the click (D-75's shape).

    Two booleans because they are two facts and a screen needs both:
    `online_payments_available` decides whether the top-up form is offered at all, and
    `provider_orders_available` decides what the screen may promise once it is submitted.

    Neither carries a default, for the reason on `TopUpIntentOut.provider_order_id`: a
    missing key must not read as `false`, which would render "online payment is switched
    off for your account" out of our own ignorance rather than out of the server's answer.

    NO reason code is published. `reason` names OUR configuration state and a client
    cannot act on "no_webhook_secret"; telling them which of our secrets is missing is an
    internals leak. It is logged where an operator can reach it (`payments_unavailable`).
    """

    online_payments_available: bool
    provider_orders_available: bool
    #: The band one top-up must fall in (`billing/topup_band`), exact decimal strings, so
    #: the form hints the same amounts the intent route enforces.
    min_topup_inr: str
    max_topup_inr: str


class CreditPackOut(Strict):
    """One purchasable pack, priced for display. Every rupee value is an exact decimal
    STRING (hard rule 7) and stays one to the DOM — nothing here is a JSON number a browser
    would parse back through a float.

    TWO RATES AND TWO TALK TIMES (D-547): what a minute costs depends on the voice the
    AGENT that takes the call speaks with, so a pack quotes both and the client picks per
    agent. Everything is derived server-side from the static catalogue, so the table a
    client sees and the rates a purchase freezes come from one source and cannot drift.
    """

    pack_id: str
    #: What the client pays (2dp), equal to the paid credits granted (1 credit = ₹1).
    amount_inr: Decimal
    paid_credits: Decimal
    #: DEPRECATED (D-547, removed next release): always "0.00". Packs no longer grant bonus
    #: credits — a bigger pack buys a cheaper minute instead. Read `clear_inr_per_min` /
    #: `studio_inr_per_min`. Still emitted through `to_paise` at 2dp, the precision it has
    #: always had on this wire: a deprecated field that changed shape would break the reader
    #: it exists to keep working.
    bonus_credits: Decimal
    #: Everything the wallet receives. Equal to `paid_credits` now that no pack bonuses.
    total_credits: Decimal
    #: DEPRECATED (D-547, removed next release): always "0". See `bonus_credits`.
    bonus_pct: Decimal
    #: ₹/min on the Clear voice, at rate precision (4dp, NUMERIC(12,4)) — a
    #: RATE, not a rupee amount, so it is not rounded to paise (the distinction
    #: `billing.service.rate_to_display` makes).
    clear_inr_per_min: Decimal
    #: ₹/min on the Studio voice. Never below `clear_inr_per_min`.
    studio_inr_per_min: Decimal
    #: Whole minutes the credits buy on the Clear voice, floored (you do not get a partial
    #: minute, and rounding UP would advertise talk time the credits do not cover). A
    #: display estimate, not a billed figure.
    clear_minutes: int
    #: The same on the Studio voice. Always the smaller of the two.
    studio_minutes: int
    #: DEPRECATED (D-547, removed next release): equal to `clear_inr_per_min`. It was the
    #: bonus-derived effective rate; there is no single "effective rate" for a pack any
    #: more, and this holds the cheaper of the two so an unmigrated reader under-quotes
    #: rather than over-quotes.
    effective_rate_inr_per_min: Decimal
    #: DEPRECATED (D-547, removed next release): equal to `clear_minutes`.
    talk_time_minutes: int
    #: The single "best value" badge.
    best_value: bool


class RateCardChangeOut(Strict):
    """A card that has been recorded and starts on a date that has not arrived.

    **IT DOES NOT REPRICE ANYTHING TODAY**, and the field it hangs off says so: `packs` is
    what a top-up made ON OR AFTER `effective_from` will freeze onto its lot, and credit
    bought before then keeps the rates it was bought at for as long as it lasts (Terms §6.1;
    `credit_lots` is what makes that structural rather than a policy).
    """

    #: The instant the new rates start, ISO-8601 with an offset. The console renders it in
    #: IST like every other instant it shows.
    effective_from: str
    #: The whole ladder as it will stand — the same rows as `packs`, priced from the
    #: scheduled card, so a console can diff the two without arithmetic of its own.
    packs: list[CreditPackOut]


class WorkedMonthVoiceOut(Strict):
    """One voice's worked month, priced on the server from the card in force."""

    voice: VoiceTier
    #: The pack whose frozen rate prices the month: the smallest pack whose credits cover
    #: it on this voice, else the largest (a bigger month is bought as several packs).
    pack_id: str
    #: That pack's rate for this voice, at rate precision (`NUMERIC(12,4)`).
    inr_per_min: Decimal
    #: `minutes x inr_per_min`, to the paisa.
    talk_inr: Decimal
    #: Talk time, one phone number for the month and the platform fee if one is charged.
    #: Null while no number price is attested: an all-in figure without it would be short.
    total_inr: Decimal | None
    #: `total_inr / minutes`, to the paisa: what a minute costs with everything in it.
    all_in_inr_per_min: Decimal | None


class WorkedMonthOut(Strict):
    """A month of calling priced all-in from the live card, so no page does money
    arithmetic in a browser. It is an illustration of the card, not a quote: a real month
    bills the seconds actually talked, in `billing_step_seconds` steps."""

    #: The example's billed minutes in a month. A volume, not a price.
    minutes: int
    #: Phone numbers the example includes.
    numbers: int
    number_inr_per_month: Decimal | None
    platform_fee_inr_per_month: Decimal | None
    #: Every voice an agent can be put on today, in card order.
    voices: list[WorkedMonthVoiceOut]
    #: The sentence for a GST-registered buyer, rendered verbatim beside the figure.
    registered_buyer_note: str


class CreditPacksOut(Strict):
    """The pack rate card: six packs, each with a Clear and a Studio ₹/min.

    The "from" figures are DERIVED MINIMA over the rows below, never typed, so the site
    cannot lead with a rate no pack delivers — the rule that survives D-547 unchanged. The
    two tier LABELS obey the same rule for a different kind of value: the name a client
    reads for a voice crosses the wire from `rates.VOICE_TIER_LABELS`, so the marketing
    site renders a name we chose once rather than a copy that drifts from it.
    """

    #: What a minute lists at: the `starter` pack's Clear rate, ₹5.00. ⚠ It used to be the
    #: live `self_serve_inr_per_min` setting; since D-547 the card is static and this is the
    #: entry rung of it. The setting still exists and still dates a row
    #: (`billing/list_rates.SELF_SERVE_PER_MIN`), and it no longer prices this card.
    list_rate_inr_per_min: Decimal
    #: DEPRECATED (D-547, removed next release): equal to `from_clear_inr_per_min`. A
    #: single "from" rate cannot describe a two-voice card; it holds the cheaper voice so an
    #: unmigrated reader under-quotes rather than over-quotes.
    from_inr_per_min: Decimal
    #: The lowest Clear rate any pack delivers — the marketing site's "from ₹X/min".
    from_clear_inr_per_min: Decimal
    #: The lowest Studio rate any pack delivers.
    from_studio_inr_per_min: Decimal
    #: What a CLIENT calls the voice the `clear_*` rates price — `rates.VOICE_TIER_LABELS`
    #: ("Clear"), crossed over the wire rather than copied into the web (founder decision,
    #: 7 Sep 2026), so a page cannot print a name the API never sent
    #: (`apps/web/tests/marketingPages.test.tsx`). A rung names no supplier: who speaks it is
    #: ours to change without a client-visible rename.
    clear_tier_label: str
    #: The same for the voice the `studio_*` rates price ("Studio").
    studio_tier_label: str
    #: The voice quality no agent can be put on on this deployment, or null when both can.
    #: Its rates are still real and still frozen on credit bought today; pages say so with
    #: `voice_not_offered_notice` beside its table rather than hiding it. Per deployment
    #: because it follows the voice engine (`voice_tier_not_offered`).
    voice_not_offered: VoiceTier | None
    #: The one sentence saying why, rendered verbatim. Null exactly when the field above is.
    voice_not_offered_notice: str | None
    packs: list[CreditPackOut]
    #: The next SCHEDULED change to these rates, or `null` when none is (the ordinary
    #: state). A client whose next top-up will cost more can see it here before the day
    #: arrives — which is the whole point of the thirty-day notice period the ops console
    #: enforces (`billing/list_rates.CARD_NOTICE_DAYS`). Only the SOONEST is published: a
    #: client planning a top-up needs to know what changes next, and a ladder of future
    #: cards is an operator's view, not theirs.
    next_change: RateCardChangeOut | None = None
    #: The monthly platform fee every client pays on top of calling credit, as a separate
    #: payment (D-707), or `null` while the platform-wide switch is off or unpriced. Read
    #: live from the ops console, so a page never quotes a fee nobody is charged.
    platform_fee_inr_per_month: Decimal | None = None
    #: What one phone number costs a month (D-665), the operator-attested price
    #: (`campaigns/number_pricing.attested_price_inr`); null while none is recorded, when a
    #: page says a monthly number fee is shown before buying rather than quoting a figure.
    number_inr_per_month: Decimal | None = None
    #: How many months after purchase the credit bought today lapses, stated wherever a pack
    #: is sold (D-840); null when credit bought now does not expire, which on the signed-in
    #: card includes an account that has not accepted the Terms stating expiry (D-900).
    credit_expiry_months: int | None = None
    #: The IST day credit bought today would lapse on, so a buy screen can state the date at
    #: purchase (Terms 6.1). A day, not an instant, so the card stays the same all day for the
    #: public cache. The lot is stamped when the money is credited, so a bank transfer that
    #: lands later lapses later; null when credit bought now does not expire.
    credit_lapses_on_if_bought_now: date | None = None
    #: The step a call is billed in, in seconds (`rates.CLIENT_PULSE_SECONDS`), so a page
    #: states the step the debit uses rather than a copy of it (G8-3).
    billing_step_seconds: int = int(CLIENT_PULSE_SECONDS)
    #: A month of calling priced all-in from this card; null only when no voice is
    #: on offer.
    worked_month: WorkedMonthOut | None = None


class WebhookAck(Strict):
    # `credited` = a payment landed on the wallet; `refunded` = a refund debited it;
    # `refund_held` = a dashboard refund's credit was set aside until it processes;
    # `duplicate` = we had already applied this event; `failed`/`authorized` = a payment
    # state that moves no money; `refund_failed` = a refund Razorpay could not process;
    # `unattributed` = a payment or refund naming no account of ours, alarmed and left to
    # the daily reconciliation; `mandate` = a token state; `dispute` = a dispute event;
    # `ignored` = no handler; `reconciling` = a retry signed with the secret we replaced, so the
    # payments were asked for from Razorpay instead of read from it.
    status: EventStatus
    event: str
    payment_id: str | None = None
    entry_id: UUID | None = None
    amount_inr: Decimal | None = None
    balance_inr: Decimal | None = None


class CheckoutCallbackIn(Strict):
    """The three fields Razorpay Checkout hands back to the browser on success.

    Named exactly as the provider names them so the frontend forwards them verbatim; the
    server is where they are verified (never in the browser).
    """

    razorpay_order_id: str = Field(min_length=1, max_length=64)
    razorpay_payment_id: str = Field(min_length=1, max_length=64)
    razorpay_signature: str = Field(min_length=1, max_length=256)


class CheckoutCallbackOut(Strict):
    """What the confirmation route tells the browser once the signature verifies.

    `credit_pending` is TRUE deliberately and always: the callback proves authenticity but
    carries no amount and no tenant, so the wallet credit follows from the webhook. The UI
    should show "payment received, balance updating" rather than asserting a new balance it
    has not been told — the same honesty `provider_order_pending` keeps on the intent.
    """

    verified: Literal[True]
    payment_id: str
    order_id: str
    credit_pending: bool


@router.get(
    "/capability",
    response_model=TopUpCapabilityOut,
    openapi_extra=permission_meta("billing:read"),
    summary="Can this deployment take an online payment, and can it create an order?",
    description=(
        "A RENDERING HINT, never the check (D-75). The intent route asks the same "
        "selector and remains the authority; a stale answer here costs a refusal, "
        "never a payment."
    ),
)
async def read_topup_capability(_principal: TopUpRead) -> TopUpCapabilityOut:
    """Answered from `payment_capability()` — the SAME selector every other surface
    asks, so a screen cannot offer what the route will refuse. The amount band is
    `billing/topup_band`'s, the one the intent route checks."""
    capability = payment_capability()
    if not capability.available:
        # Logged, not returned. An operator reading `payments_unavailable` gets the
        # authored reason; the client gets two booleans they can act on.
        log.info("topup_capability_unavailable", extra={"reason": capability.reason or "unknown"})
    elif not capability.creates_orders:
        log.info(
            "topup_orders_unavailable",
            extra={"reason": capability.orders_reason or "unknown"},
        )
    return TopUpCapabilityOut(
        online_payments_available=capability.available,
        provider_orders_available=capability.creates_orders,
        min_topup_inr=str(to_paise(topup_min_inr())),
        max_topup_inr=str(to_paise(topup_max_inr())),
    )


def _floored_minutes(pack: CreditPack, voice: VoiceTier) -> int:
    """Whole minutes this pack buys on one voice.

    Floored, never rounded: a client does not buy a fraction of a minute, and rounding UP
    would advertise talk time the credits do not cover.
    """
    return int(
        pack_talk_time_minutes(pack, voice=voice).quantize(Decimal("1"), rounding=ROUND_DOWN)
    )


def _pack_out(pack: CreditPack) -> CreditPackOut:
    """Price one pack for the table, from the static catalogue. Every derivation happens
    here — never in the browser — so the money arithmetic lives in the one language with an
    exact decimal type."""
    clear_rate = pack.clear_inr_per_min.quantize(MONEY_Q, rounding=ROUNDING)
    clear_minutes = _floored_minutes(pack, VALUE_VOICE_TIER)
    return CreditPackOut(
        pack_id=pack.pack_id,
        amount_inr=to_paise(pack.amount_inr),
        paid_credits=to_paise(pack.paid_credits),
        bonus_credits=to_paise(pack.bonus_credits),
        total_credits=to_paise(pack.total_credits),
        bonus_pct=pack.bonus_pct,
        # Rates stay at NUMERIC(12,4): rounding one to paise would break the client's only
        # arithmetic on it (rate x minutes), the reason `rate_to_display` exists.
        clear_inr_per_min=clear_rate,
        studio_inr_per_min=pack.studio_inr_per_min.quantize(MONEY_Q, rounding=ROUNDING),
        clear_minutes=clear_minutes,
        studio_minutes=_floored_minutes(pack, PREMIUM_VOICE_TIER),
        effective_rate_inr_per_min=clear_rate,
        talk_time_minutes=clear_minutes,
        best_value=pack.best_value,
    )


#: The worked month's volume: 3,000 billed minutes is 2,000 answered calls of a minute and a
#: half, a busy small business's month. A count of minutes, never a price.
WORKED_MONTH_MINUTES: Final = 3000
#: The worked month includes the one phone number most accounts start with.
WORKED_MONTH_NUMBERS: Final = 1

#: The GST-registered buyer's side of `gst.GST_STATUS_SENTENCE`: no GST charged also
#: means no input tax credit, so the fair comparison is against another supplier's price
#: before GST. Client-facing; names nobody.
REGISTERED_BUYER_GST_NOTE: Final = (
    "If your business is registered for GST: we charge no GST, so there is no input tax "
    "credit to claim on what you pay us. Compare our price with another supplier's price "
    "before GST, not with the total you pay them."
)


def _month_pack(packs: tuple[CreditPack, ...], voice: VoiceTier, minutes: int) -> CreditPack:
    """The smallest pack whose credits cover `minutes` on `voice`, else the largest.

    Not the cheapest rung on the card: somebody buying one month buys the pack that covers
    it, and quoting the largest pack's rate to them would price a purchase they did not make.
    """
    by_size = sorted(packs, key=lambda pack: pack.total_credits)
    for pack in by_size:
        if pack_talk_time_minutes(pack, voice=voice) >= minutes:
            return pack
    return by_size[-1]


def worked_month_out(
    packs: tuple[CreditPack, ...],
    *,
    offered: tuple[VoiceTier, ...],
    number_inr: Decimal | None,
    platform_fee_inr: Decimal | None,
) -> WorkedMonthOut | None:
    """Price `WORKED_MONTH_MINUTES` on every offered voice, in NUMERIC, rounded once each."""
    if not packs or not offered:
        return None
    minutes = Decimal(WORKED_MONTH_MINUTES)
    voices: list[WorkedMonthVoiceOut] = []
    for voice in offered:
        pack = _month_pack(packs, voice, WORKED_MONTH_MINUTES)
        rate = pack.inr_per_min(voice)
        talk = to_paise(rate * minutes)
        total = (
            None
            if number_inr is None
            else to_paise(
                talk + number_inr * WORKED_MONTH_NUMBERS + (platform_fee_inr or Decimal(0))
            )
        )
        voices.append(
            WorkedMonthVoiceOut(
                voice=voice,
                pack_id=pack.pack_id,
                # A rate, at the card's own precision, as `_pack_out` publishes it.
                inr_per_min=rate.quantize(MONEY_Q, rounding=ROUNDING),
                talk_inr=talk,
                total_inr=total,
                all_in_inr_per_min=None if total is None else to_paise(total / minutes),
            )
        )
    return WorkedMonthOut(
        minutes=WORKED_MONTH_MINUTES,
        numbers=WORKED_MONTH_NUMBERS,
        number_inr_per_month=number_inr,
        platform_fee_inr_per_month=platform_fee_inr,
        voices=voices,
        registered_buyer_note=REGISTERED_BUYER_GST_NOTE,
    )


@router.get(
    "/packs",
    response_model=CreditPacksOut,
    openapi_extra=permission_meta("billing:read"),
    summary="The prepaid credit-pack rate card: two per-minute rates on every pack",
    description=(
        "The static pack catalogue (`billing/credit_packs.py`), each pack priced for "
        "display: the credits, the Clear and Studio per-minute rates, and the talk time "
        "the credits buy on each voice. Selecting a pack starts a top-up intent with its "
        "`pack_id`. `bonus_credits`, `bonus_pct`, `effective_rate_inr_per_min` and "
        "`talk_time_minutes` are DEPRECATED (D-547) and go next release."
    ),
)
async def read_credit_packs(session: RateCardSession, principal: TopUpRead) -> CreditPacksOut:
    """The rate card IN FORCE, and the next change to it if one is scheduled.

    ⚠ **THIS USED TO READ THE STATIC CATALOGUE, AND READING IT WOULD NOW BE A LIE (D-550).**
    The card became operator-editable and effective-dated: `billing/service.rate_card_at` is
    what a purchase freezes onto its lot, and it resolves the DATED card. A screen rendered
    from the constant would quote a rate the very next top-up does not charge — the exact
    "what a client is shown is what they get" promise this docstring was making. The
    catalogue survives as the per-cell fallback inside `card_at`, which is why a deployment
    that has never recorded a card sees no change at all.

    The rates are the same for everyone, from the builder the public route uses. The one
    thing read about the account is whether credit it buys now would lapse: not until its
    owner has accepted the Terms that say so (D-900, `credit_expiry_months_for`).
    """
    assert principal.tenant_id is not None  # client realm; `requires()` resolves it
    return await stated_for_account(await rate_card_out(session), tenant_id=principal.tenant_id)


async def stated_for_account(card: CreditPacksOut, *, tenant_id: UUID) -> CreditPacksOut:
    """`card` with the credit term this account's next purchase would actually get.

    Read on the tenant's own session: `legal_acceptances` is tenant-scoped and the card's
    session is the global one. The public card keeps the platform term, which is what an
    account that signs up now accepts."""
    async with tenant_session(tenant_id) as session:
        months = await credit_expiry_months_for(session, tenant_id=tenant_id)
    if months is not None or card.credit_expiry_months is None:
        return card
    return card.model_copy(
        update={"credit_expiry_months": None, "credit_lapses_on_if_bought_now": None}
    )


#: On an engine that does not sell its own voices by band the cheaper rung has no attested
#: invoice figure, so hard rule 7 keeps every voice in it off the picker.
#: Client-facing (billing, pricing page): short, and naming no supplier (D-679).
_UNPRICED_VOICE_NOTICE: Final = (
    "Not open yet: we are still confirming what this voice costs to run. Credit you buy "
    "today keeps its rate, and moving an agent onto it later costs nothing."
)
#: On an engine whose own voices are sold by band (D-681), a rung no band is sold as.
_NOT_YET_OPENED_NOTICE: Final = (
    "Not open on your account yet. Credit you buy today keeps its rate, and moving an agent "
    "onto it later costs nothing."
)


def voice_tier_not_offered(engine: str, *, studio_ready: bool) -> tuple[VoiceTier, str] | None:
    """The rung no agent can be put on under `engine`, with the sentence a page shows.

    On an engine that sells its own voices by band, the rungs those bands are sold as are the
    ones on offer (`engine_minutes.client_rungs`), less a rung whose voices wait on a setup
    step: the Studio rung until our Cartesia key is held and its minute is attested
    (`studio_ready`, D-688).
    Everywhere else the cheaper rung is unpriced.
    """
    sold = client_rungs(engine)
    if sold is not None:
        waiting = rungs_awaiting_setup(engine, studio_ready=studio_ready)
        held = [tier for tier in VOICE_TIERS if tier not in set(sold.values()) or tier in waiting]
        return (held[0], _NOT_YET_OPENED_NOTICE) if held else None
    return VALUE_VOICE_TIER, _UNPRICED_VOICE_NOTICE


async def _studio_on_sale(session: AsyncSession, *, engine: str, at: datetime) -> bool:
    """On an engine whose voices are sold by band: is Studio open on this deployment
    (`studio_voices.studio_open_to`) and its minute attested? False elsewhere, where the
    answer is not asked."""
    if engine not in BAND_SOLD_ENGINES:
        return False
    if own_voice_rate_key(engine) not in await attested_rate_keys(session, engine=engine, at=at):
        return False
    return await studio_open_to(session, tenant_id=None)


def _published_platform_fee() -> Decimal | None:
    """The fee a public page may quote: only while the switch is on and priced."""
    switch = fee_switch()
    return to_paise(switch.amount_inr) if switch.charging and switch.amount_inr else None


async def rate_card_out(session: AsyncSession) -> CreditPacksOut:
    """THE ONE PLACE THE RATE CARD IS PRICED FOR A READER. Both the authenticated `/packs`
    read and the public `/v1/public/rate-card` read call this, so the two surfaces cannot
    disagree about a rate, and `tests/public_rate_card_test.py` pins every row against
    `PACK_CATALOGUE` directly — the tuple the margin guard scores.

    NO ARGUMENT ANY MORE (D-547). It used to take the live `self_serve_inr_per_min` and
    derive every row from it; the rates are now the catalogue's own, so passing anything in
    would be passing a number this function must not use. `list_rate_inr_per_min` is the
    `starter` pack's Clear rate — the entry rung, which is what "list rate" always meant.

    The two "from" figures are minima over the priced rows rather than over the catalogue,
    so a rate that quantization moved is the rate the site leads with.

    **ASYNC AND SESSION-TAKING SINCE D-550**, because the rates are no longer a constant:
    the card in force is resolved from `platform_list_rates` at this instant, and the
    SOONEST scheduled card — if there is one — is published beside it so a client can see a
    rise before the day it lands. Both come from one function each
    (`list_rates.card_at`, `list_rates.pending_cards`), which is what stops this route and
    the ops console being two opinions about what a minute will cost.
    """
    now = datetime.now(UTC)
    in_force = card_with_rates(await card_at(session, at=now))
    scheduled = await pending_cards(session, at=now)
    packs = [_pack_out(pack) for pack in in_force]
    from_sarvam = min(pack.clear_inr_per_min for pack in packs)
    engine = get_settings().engine
    months = credit_expiry_months()
    not_offered = voice_tier_not_offered(
        engine, studio_ready=await _studio_on_sale(session, engine=engine, at=now)
    )
    number = await attested_price_inr(session)
    number_inr = None if number is None else to_paise(number.inr_per_month)
    platform_fee = _published_platform_fee()
    held = not_offered[0] if not_offered else None
    return CreditPacksOut(
        list_rate_inr_per_min=packs[0].clear_inr_per_min,
        from_inr_per_min=from_sarvam,
        from_clear_inr_per_min=from_sarvam,
        from_studio_inr_per_min=min(pack.studio_inr_per_min for pack in packs),
        # From the ONE definition, never a string typed here. `rates.voice_tier_label` is
        # where the two names live (added 7 Sep 2026 with the founder's decision); every
        # other client-facing surface that comes to name a voice reads the same function,
        # so a client cannot meet two names for one voice. As of this commit this route is
        # its only caller — the wallet and the agent screens are other lanes' files.
        clear_tier_label=voice_tier_label(VALUE_VOICE_TIER),
        studio_tier_label=voice_tier_label(PREMIUM_VOICE_TIER),
        voice_not_offered=held,
        voice_not_offered_notice=not_offered[1] if not_offered else None,
        packs=packs,
        platform_fee_inr_per_month=platform_fee,
        number_inr_per_month=number_inr,
        worked_month=worked_month_out(
            tuple(in_force),
            offered=tuple(tier for tier in VOICE_TIERS if tier != held),
            number_inr=number_inr,
            platform_fee_inr=platform_fee,
        ),
        credit_expiry_months=months,
        credit_lapses_on_if_bought_now=(
            None if months is None else expires_at_for(now, months=months).date()
        ),
        # ONLY THE SOONEST. An operator may have several cards on the books; a client
        # planning a top-up needs to know what changes NEXT, and a ladder of future prices
        # on a buy screen is an operator's view rather than theirs.
        next_change=(
            None
            if not scheduled
            else RateCardChangeOut(
                effective_from=scheduled[0].effective_from.isoformat(),
                packs=[_pack_out(pack) for pack in card_with_rates(scheduled[0].cells)],
            )
        ),
    )


@public_router.get(
    "/rate-card",
    response_model=CreditPacksOut,
    summary="The self-serve rate card — list rate and credit packs — for the public site",
    description=(
        "Unauthenticated and identical for everyone. The list rate (the entry pack's "
        "Clear rate), the lowest rate any pack delivers on each voice, the client-facing "
        "name of each voice tier, and the static pack catalogue: amount, credits, both "
        "per-minute rates and both talk times. The same builder serves the authenticated "
        "`/v1/billing/topups/packs`. Nothing about the caller is read or returned."
    ),
)
async def read_public_rate_card(response: Response, session: RateCardSession) -> CreditPacksOut:
    """No principal, no tenant, no permission — deliberately, and declared as such in
    `check_public_routes.UNAUTHENTICATED_ROUTES`. Reads the published card and the next
    scheduled change (two indexed reads of a platform table with no `tenant_id`); writes
    nothing; logs nothing (there is nothing about the caller to log).

    ⚠ **IT READS THE DATABASE AGAIN SINCE D-550**, which the 60-second cache window was
    re-argued for above. The alternative — leaving the world's copy of the ladder on the
    static catalogue while the console can move it — is a marketing page quoting a price the
    product will not sell at, which is the one thing a public rate card must never do."""
    response.headers["Cache-Control"] = RATE_CARD_CACHE_CONTROL
    return await rate_card_out(session)


@router.post(
    "/intent",
    response_model=TopUpIntentOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Start a prepaid top-up — prices it, binds it to this tenant, creates the order (D-98)",
    description=(
        "Creates the provider-side order when this deployment holds the API secret. "
        "It does not today — no Razorpay account is provisioned — so `provider_order_id` "
        "is null and `provider_order_pending` is true. Idempotent on a server-derived "
        "key: the same tenant asking for the same amount twice gets one order."
    ),
)
async def create_topup_intent(payload: TopUpIntentIn, principal: TopUpWrite) -> TopUpIntentOut:
    """The tenant comes from the verified session, never from the body — a top-up
    intent that named its own tenant would let anyone bind a payment to anyone.

    Order of operations is the correctness argument, and each step is cheap-before-dear:
    validate, then ask the seam, then check the plan, and only then spend a network call
    on the provider. Everything that can refuse, refuses before anything is written.
    """
    assert principal.tenant_id is not None
    tenant_id = principal.tenant_id

    # A pack prices itself from the catalogue; a free-form top-up prices from the body. The
    # model validator has already guaranteed exactly one is set, so this is the ONE place the
    # amount is resolved and the pack id is bound to the payment.
    if payload.pack_id is not None:
        pack = pack_by_id(payload.pack_id)
        if pack is None:
            raise ProblemError.business_rule(
                "unknown_credit_pack",
                "That credit pack is not one we offer.",
                remediation="Pick a pack from the list, or add a free-form amount instead.",
            )
        amount = to_paise(pack.amount_inr)
        pack_id: str | None = pack.pack_id
    else:
        assert payload.amount_inr is not None, "the model validator proved one source is set"
        amount = to_paise(payload.amount_inr)
        pack_id = None

    low, high = topup_min_inr(), topup_max_inr()
    if amount < low or amount > high:
        raise ProblemError.business_rule(
            "topup_amount_out_of_range",
            f"A top-up is between {display_inr(low)} and {display_inr(high)}.",
            remediation="Adjust the amount, or contact us for a larger prepayment.",
        )

    # ONE selector, shared with the receiver (`billing/payments.py`). This route used to
    # read `settings.razorpay_key_id` directly and conclude for itself that payments
    # worked — a credential is not a statement that the capability exists, and a second
    # read of the same settings is how a screen ends up offering what the route refuses.
    # The refusal writes NOTHING: no receipt is minted, no row is touched.
    capability = payment_capability()
    if not capability.available:
        raise payments_not_configured(capability.reason)
    key_id = get_settings().razorpay_key_id
    assert key_id is not None, "the capability check proved this is set"

    async with tenant_session(tenant_id) as session:
        tier = await plan_tier_of(session, tenant_id)
    if tier not in PREPAID_TIERS:
        raise ProblemError.business_rule(
            "topup_not_available",
            "This account is invoiced, not prepaid.",
            remediation="Your plan is billed on its retainer; there is nothing to top up.",
        )

    # THE one conversion to the provider's unit, and it refuses rather than rounds
    # (`payments.inr_to_paise`). It used to be an inline `to_integral_exact()` here,
    # which silently rounded — see that function for why that was correct only by
    # accident. One way per problem: the adapter converts through the same function.
    amount_paise = inr_to_paise(amount)
    receipt = await _unpaid_receipt(
        tenant_id=tenant_id, amount_inr=amount, pack_id=pack_id, at=datetime.now(UTC)
    )
    notes = {NOTES_TENANT_KEY: str(tenant_id)}
    if pack_id is not None:
        # Into the order by construction, so the receiver grants the bonus from the payment
        # itself and never from a frontend it has to trust (the argument `NOTES_TENANT_KEY`
        # carries for the tenant, applied to the pack).
        notes[NOTES_PACK_KEY] = pack_id

    def _intent(order_id: str | None) -> TopUpIntentOut:
        return TopUpIntentOut(
            tenant_id=tenant_id,
            receipt=receipt,
            amount_inr=amount,
            amount_paise=amount_paise,
            currency=SUPPORTED_CURRENCY,
            notes=notes,
            key_id=key_id,
            provider_order_id=order_id,
            provider_order_pending=order_id is None,
            pack_id=pack_id,
        )

    # THE DURABLE TRACE, WRITTEN BEFORE THE PROVIDER IS CALLED (migration e9b24c73f105).
    #
    # Until this row existed a top-up left NO record until money arrived, so a client
    # whose card was declined came back to a screen indistinguishable from one they had
    # never touched — and nobody could tell "still settling" from "nothing happened".
    # It is written FIRST, without an order id, for the reason the idempotency claim
    # commits first: a provider call that then fails must still leave the attempt behind,
    # or the one case the table exists for is the one case it misses.
    #
    # It is NOT money and it may not refuse a payment — but at THIS point nothing has been
    # ordered and no money can move, so a failure here is raised rather than swallowed
    # (the client retries and nothing is lost). Once an order exists the balance of that
    # judgement flips, and `_remember_order` below says so.
    async with tenant_session(tenant_id) as session:
        await record_attempt(
            session,
            tenant_id=tenant_id,
            receipt=receipt,
            amount_inr=amount,
            provider_order_id=None,
            pack_id=pack_id,
        )

    if not capability.creates_orders:
        # No API secret on this deployment (`no_api_secret`), which is every deployment
        # today. The receipt is real and the amount is priced, so the bank-transfer path
        # in `runbooks/topup-payments.md` §3 has a reference to quote; nothing is
        # fabricated in `provider_order_id`.
        log.info(
            "topup_intent_without_order",
            extra={"tenant_id": str(tenant_id), "reason": capability.orders_reason or "unknown"},
        )
        return _intent(None)

    intent = await _create_order_once(
        tenant_id=tenant_id, amount_inr=amount, receipt=receipt, notes=notes, build=_intent
    )
    if intent.provider_order_id is not None:
        await _remember_order(
            tenant_id=tenant_id,
            receipt=receipt,
            amount_inr=amount,
            pack_id=pack_id,
            order_id=intent.provider_order_id,
        )
    return intent


async def _unpaid_receipt(
    *, tenant_id: UUID, amount_inr: Decimal, pack_id: str | None, at: datetime
) -> str:
    """The key of this request, stepped past every order in the same window that a payment
    has already been taken on (`payments.topup_receipt`): a paid order cannot be paid again.
    Ends because each step needs one more paid attempt row."""
    receipt = topup_receipt(tenant_id=tenant_id, amount_inr=amount_inr, at=at, pack_id=pack_id)
    async with tenant_session(tenant_id) as session:
        while await attempt_paid(session, tenant_id=tenant_id, receipt=receipt):
            receipt = topup_receipt(
                tenant_id=tenant_id,
                amount_inr=amount_inr,
                at=at,
                pack_id=pack_id,
                after_paid=receipt,
            )
    return receipt


async def _remember_order(
    *, tenant_id: UUID, receipt: str, amount_inr: Decimal, pack_id: str | None, order_id: str
) -> None:
    """Fill the provider's order id onto the attempt row — and NEVER fail the payment.

    This runs AFTER a live order exists at the provider, which inverts the judgement made
    one function up: raising here would turn a real, payable order into an error the
    client sees, and they would click again and get a second order for the same money.
    The row is a narrative and the ledger is the record, so the worst a lost write costs
    is that the webhook cannot find this attempt to mark — which `settle_attempt` already
    treats as ordinary rather than as an error.

    Swallowed, but never SILENTLY: it alerts, because an attempt table that stops learning
    order ids degrades into exactly the blind screen it was built to end.
    """
    try:
        async with tenant_session(tenant_id) as session:
            await record_attempt(
                session,
                tenant_id=tenant_id,
                receipt=receipt,
                amount_inr=amount_inr,
                provider_order_id=order_id,
                pack_id=pack_id,
            )
    except Exception:
        alert("ROUTE_HANDLER", "topup_attempt_not_recorded")
        log.warning("topup_attempt_order_unrecorded", extra={"tenant_id": str(tenant_id)})


async def _create_order_once(
    *,
    tenant_id: UUID,
    amount_inr: Decimal,
    receipt: str,
    notes: dict[str, str],
    build: Callable[[str | None], TopUpIntentOut],
) -> TopUpIntentOut:
    """Create at most ONE provider order per derived key, and replay it thereafter.

    `claim_idempotency` is this repository's answer to "the same client-initiated
    mutation, twice", and the key is derived server-side by `topup_receipt` rather than
    read off a header — `crm.routes.call_back`'s pattern, because a second CLICK mints a
    second header and would place the side effect twice.

    **The claim commits BEFORE the network call, in its own transaction.** Two clicks
    racing would otherwise both be inside `INSERT … ON CONFLICT`, so the loser blocks on
    the unique index until the winner's transaction ends — i.e. a database lock held
    across a call to a payment provider, which is the one thing BACKEND-PATTERNS §5 names
    outright. Committing first turns that into the CAS the machinery is designed around:
    the loser reads `processing` and gets `idempotent_request_in_flight` with a
    `Retry-After`, and a crashed attempt is retaken after `CLAIM_LEASE`.

    The scope is the TENANT, with no user: `scope_key(tenant_id=…, user_id=None)`. A
    top-up belongs to the organization's wallet, not to whoever clicked — two owners
    submitting the same amount at the same moment want one order, not one each.
    """
    scope = scope_key(tenant_id=tenant_id, user_id=None)
    request_hash = body_hash({"tenant_id": str(tenant_id), "receipt": receipt})

    async with tenant_session(tenant_id) as session:
        claim = await claim_idempotency(
            session,
            scope=scope,
            route=INTENT_ROUTE,
            method="POST",
            key=receipt,
            request_hash=request_hash,
        )
    if claim.state == "replay" and claim.response_payload:
        # The SAME order, re-served. Money is stored and re-read as digit strings
        # (`model_dump(mode="json")`), so a replay cannot be the place a Decimal becomes
        # a float.
        return TopUpIntentOut.model_validate(claim.response_payload)

    try:
        order = await razorpay_orders().create_order(
            amount_inr=amount_inr, receipt=receipt, notes=notes
        )
    except Exception:
        # Never swallowed, and never left `processing`: a failed attempt that kept the
        # claim would refuse the client's own retry as "already in flight" for ten
        # minutes. Marking it failed lets the very next click retake it by CAS.
        async with tenant_session(tenant_id) as session:
            await fail_idempotency(session, claim=claim)
        raise

    result: TopUpIntentOut = build(order.order_id)
    async with tenant_session(tenant_id) as session:
        # OUR record of the order: its tenant and the amount it was for, which the webhook
        # checks a captured payment against (`payment_objects.verify_order`).
        await record_route(
            session,
            tenant_id=tenant_id,
            object_id=order.order_id,
            kind="order",
            purpose=TOPUP,
            amount_inr=amount_inr,
        )
        await complete_idempotency(
            session,
            claim=claim,
            response_status=200,
            response_payload=result.model_dump(mode="json"),
        )
    log.info(
        "topup_order_created",
        extra={"tenant_id": str(tenant_id), "order_id": order.order_id},
    )
    return result


@router.post(
    "/callback",
    response_model=CheckoutCallbackOut,
    openapi_extra=permission_meta("org:manage"),
    summary="Verify the Checkout callback signature (order_id|payment_id, key_secret)",
    description=(
        "After a successful Checkout the browser posts back razorpay_order_id, "
        "razorpay_payment_id and razorpay_signature. This verifies the signature on the "
        "SERVER with the key_secret — a different scheme and a different secret from the "
        "webhook — and rejects a mismatch. It does NOT credit the wallet: the callback "
        "carries no amount, so the credit follows from the webhook."
    ),
)
async def confirm_topup_callback(
    payload: CheckoutCallbackIn, principal: TopUpWrite
) -> CheckoutCallbackOut:
    """Authenticity, not money. The signature proves Razorpay produced this order/payment
    pair; a forged `razorpay_order_id` cannot round-trip its own signature.

    The secret is the KEY SECRET (`razorpay_api_secret`), never the webhook secret — the
    two verifiers are separate functions naming the secret they take precisely so this
    cannot be got wrong silently. A deployment with no key secret cannot verify a callback
    and refuses rather than waving it through.

    Reason it does not credit here: the callback has no amount and no tenant notes, so
    constructing a wallet credit from it would be guessing. The webhook (which carries
    both) is the single writer, idempotent on the payment id — so a client who returns on
    the callback sees "received, updating" and the balance moves when the webhook lands.
    """
    assert principal.tenant_id is not None

    capability = payment_capability()
    if not capability.available:
        raise payments_not_configured(capability.reason)
    key_secret = razorpay_api_secret()
    if key_secret is None:
        # Without the key secret there is no way to verify a callback — refuse rather than
        # accept an unverifiable "payment succeeded" from the browser.
        raise payments_not_configured(capability.orders_reason)

    if not verify_checkout_signature(
        key_secret=key_secret,
        order_id=payload.razorpay_order_id,
        payment_id=payload.razorpay_payment_id,
        signature=payload.razorpay_signature,
    ):
        log.warning("topup_callback_bad_signature", extra={"tenant_id": str(principal.tenant_id)})
        raise ProblemError(
            kind="auth",
            code="payment_signature_invalid",
            title="Payment could not be verified",
            detail="We could not confirm this payment was genuine.",
            remediation="Do not retry the payment. Contact us if it was debited.",
        )

    # THE ORDER MUST BE ONE WE MADE FOR THIS ACCOUNT (D-735). The signature proves Razorpay
    # produced the pair, not whose order it was: without this, one client could post back
    # another client's genuine order and be told it was theirs.
    route = await route_for(payload.razorpay_order_id)
    if route is None or route.kind != "order" or route.tenant_id != principal.tenant_id:
        log.warning("topup_callback_foreign_order", extra={"tenant_id": str(principal.tenant_id)})
        raise ProblemError(
            kind="not_found",
            code="payment_order_unknown",
            title="Payment could not be matched",
            detail="This payment does not belong to an order made from this account.",
            remediation="Do not retry the payment. Contact us if it was debited.",
        )

    log.info(
        "topup_callback_verified",
        extra={"tenant_id": str(principal.tenant_id), "payment_id": payload.razorpay_payment_id},
    )
    return CheckoutCallbackOut(
        verified=True,
        payment_id=payload.razorpay_payment_id,
        order_id=payload.razorpay_order_id,
        credit_pending=True,
    )


async def _signed_before_rotation(raw: bytes, signature: str) -> bool:
    """Whether a secret we replaced in the last day signed this."""
    global _replaced_cache
    now = time.monotonic()
    if _replaced_cache is None or _replaced_cache[0] <= now:
        async with untenanted_session() as session:
            held = await replaced_values(
                session, key="razorpay_webhook_secret", within=REPLACED_SECRET_WINDOW
            )
        _replaced_cache = (now + _REPLACED_CACHE_S, held)
    return any(
        verify_signature(secret=secret, body=raw, signature=signature)
        for secret in _replaced_cache[1]
    )


async def _refuse_unverifiable(reason: str | None) -> ProblemError:
    """Razorpay's signature header on a delivery this deployment cannot check."""
    secret_missing = not get_settings().razorpay_webhook_secret
    await note_refused(PROVIDER, "no_secret" if secret_missing else "payments_off")
    alert(
        "ROUTE_HANDLER",
        "razorpay_webhook_unconfigured",
        detail=(
            "Razorpay is sending us payment reports and its webhook secret is not saved. Save "
            "it as razorpay_webhook_secret in Platform configuration, Credentials and keys."
            if secret_missing
            else "Razorpay is sending us payment reports and payments are not fully set up: "
            f"{reason}. See Payments in the admin console."
        ),
    )
    return payments_not_configured(reason)


@webhook_router.post(
    f"/{PROVIDER}",
    response_model=WebhookAck,
    summary="Payment-captured callback → one credit_ledger entry, idempotent on the payment id",
)
async def razorpay_webhook(request: Request) -> WebhookAck:
    """Signature first, money last.

    Nothing is read out of this payload until the HMAC verifies, and nothing durable is
    written until the tenant resolves — so a forged or malformed event leaves no row at
    all, not even an inbox trace it could later be replayed from.

    Two layers of duplicate protection, deliberately:

    1. the durable inbox, claimed on `payment.captured:<payment id>` with a hash of the
       NORMALIZED facts (not the raw body), so a redelivery whose envelope gained a
       field still dedupes, while the same payment id arriving with a different amount
       is the conflict `claim_inbox_event` is designed to shout about;
    2. the ledger's own `ref`, checked under the per-tenant credit lock inside
       `credit_captured_payment`. This one is the guarantee: inbox rows are per
       delivery and can be swept, a ledger row is permanent.

    The claim and the credit share ONE transaction, which is what makes a failure
    recoverable: a crash after the claim rolls the claim back too, so the provider's
    retry is processed rather than answered "duplicate" forever (the failure mode
    `reliability/service.py` documents against the retired Clerk mirror).
    """
    raw = await request.body()

    # The SAME selector the intent route asks. Fail CLOSED: an
    # unverifiable payment feed is worse than no feed, because it credits wallets on
    # anyone's say-so. A deployment that has a key id but no webhook secret is refused
    # here AND at the intent, which is the point of one selector — the alternative is a
    # deployment that can take money and can never credit it.
    signature = request.headers.get(SIGNATURE_HEADER)
    if not signature:
        if request.headers.get(EVENT_ID_HEADER):
            # Razorpay signs only when its webhook was saved with a secret, so its event-id
            # header on an unsigned delivery is a webhook set up without one.
            await note_refused(PROVIDER, "unsigned")
            alert(
                "ROUTE_HANDLER",
                "razorpay_webhook_no_secret_at_vendor",
                detail="Razorpay is calling us without a signature. Edit the webhook in "
                "Razorpay and give it the secret saved here as razorpay_webhook_secret.",
            )
        raise refuse_unsigned(PROVIDER)
    capability = payment_capability()
    if not capability.available:
        raise await _refuse_unverifiable(capability.reason)
    secret = get_settings().razorpay_webhook_secret
    assert secret is not None, "the capability check proved this is set"
    if not verify_signature(secret=secret, body=raw, signature=signature):
        if capability.creates_orders and await _signed_before_rotation(raw, signature):
            # The old secret may have been replaced because it leaked, so nothing in this body
            # is believed: Razorpay is asked what it holds, which credits whatever this was.
            # A queue that cannot take the job raises, and Razorpay sends the event again.
            await enqueue(
                RECONCILE_JOB,
                {},
                job_id=job_id_for(
                    RECONCILE_JOB, "replaced-secret", str(int(time.time()) // _RECONCILE_BUCKET_S)
                ),
            )
            await note_received(PROVIDER)
            log.info("razorpay_webhook_replaced_secret")
            return WebhookAck(status="reconciling", event="unknown")
        await note_refused(PROVIDER, "bad_signature")
        alert("ROUTE_HANDLER", "razorpay_webhook_bad_signature")
        raise ProblemError.unauthorized("Signature verification failed.")

    try:
        envelope = json.loads(raw or b"{}")
    except json.JSONDecodeError:
        envelope = {}

    event = event_name(envelope)
    if event != SELF_TEST_EVENT:
        await note_received(PROVIDER)
    ip = client_request_ip(request)
    event_id = (request.headers.get(EVENT_ID_HEADER) or "").strip()[:64] or None

    # Past the signature check the money is REAL: Razorpay signed this delivery, so a
    # refusal here is a rupee that reached the provider and did not reach the wallet. Every
    # refusal on this path is one of ours, and each one alarms rather than sitting as a 4xx
    # in an access log while the provider retries into the same wall.
    # `razorpay_unknown_tenant` alerts for its own case, so it is not alarmed twice.
    try:
        result = await _dispatch(envelope, event=event, event_id=event_id, ip=ip)
    except ProblemError as exc:
        if exc.code not in _SELF_ALERTING_REFUSALS:
            alert(
                "ROUTE_HANDLER",
                "razorpay_money_unapplied",
                detail=(
                    "A payment event this deployment could not apply passed signature "
                    "verification, so the money is real and the wallet did not move. "
                    "Reconcile it by hand: runbooks/topup-payments.md."
                ),
                problem_code=exc.code,
                event=event,
            )
        if exc.code not in _ACKNOWLEDGED_REFUSALS:
            raise
        # Acknowledged, not refused. Notes never appear on a redelivery, and a tenant the
        # note names never appears either (`payment_tenant_unknown`), so a 4xx only
        # makes Razorpay retry for 24 hours and then DISABLE the webhook, stopping every
        # payment event after it (https://razorpay.com/docs/webhooks/best-practices/, read
        # 10 Nov 2026). Dashboard refunds, payment links and automatic refunds of
        # uncaptured payments (which also send refund events,
        # https://razorpay.com/docs/webhooks/refunds/) all arrive without our note. The
        # alarm above has fired, and the daily reconciliation lists the id
        # (`unattributed:` / `payment_tenant_unknown:` / `refund:`) and never debits a
        # wallet that holds no top-up for the payment.
        result = EventResult(status="unattributed")
    if result.status == "ignored":
        log.info("razorpay_event_ignored", extra={"event": event})
    return WebhookAck(
        status=result.status,
        event=event or "unknown",
        payment_id=result.payment_id,
        entry_id=result.entry_id,
        amount_inr=result.amount_inr,
        balance_inr=result.balance_inr,
    )


async def _dispatch(
    envelope: Any, *, event: str, event_id: str | None, ip: str | None
) -> EventResult:
    """One verified event to its handler (`billing/payment_events.py`)."""
    if event in CREDIT_EVENTS:
        return await apply_captured(envelope, event=event, event_id=event_id, ip=ip)
    if event == AUTHORIZED_EVENT:
        return await apply_payment_state(envelope, event=event, failed=False)
    if event == PAYMENT_FAILED_EVENT:
        log.info("razorpay_payment_failed", extra=failed_payment_summary(envelope))
        return await apply_payment_state(envelope, event=event, failed=True)
    if event == REFUND_CREATED_EVENT:
        return await apply_refund_created(envelope, event=event, event_id=event_id)
    if event == REFUND_PROCESSED_EVENT:
        return await apply_refund_processed(envelope, event=event, event_id=event_id, ip=ip)
    if event == REFUND_FAILED_EVENT:
        return await apply_refund_failed(envelope)
    if event in TOKEN_EVENTS:
        return await apply_token(envelope, event=event)
    if event in DISPUTE_EVENTS:
        return await apply_dispute(envelope, event=event, event_id=event_id)
    return EventResult(status="ignored")


class RefundIn(Strict):
    """An operator issuing a refund against one captured payment.

    `amount_inr` is optional: absent means "refund the full top-up recorded for this
    payment", present means a partial refund of that much. A float is refused at the
    boundary, identical to the top-up route — money crosses the wire as a string.
    """

    payment_id: str = Field(min_length=1, max_length=64)
    amount_inr: Decimal | None = Field(default=None, max_digits=10, decimal_places=2)
    reason: str = Field(min_length=1, max_length=280)

    @field_validator("amount_inr", mode="before")
    @classmethod
    def _never_a_float(cls, value: Any) -> Any:
        return refuse_json_float(value)


class RefundOut(Strict):
    refund_id: str
    payment_id: str
    amount_inr: Decimal
    # True once the compensating ledger entry has been written (an instant/processed
    # refund); False when the provider has accepted the refund but it is not yet processed,
    # in which case the `refund.processed` webhook writes the entry. NO default — the console
    # must tell "not yet applied" from "the server did not say" (TopUpIntentOut's argument).
    recorded: bool
    balance_inr: Decimal | None
    # The pack bonus credit this refund took back with it (pro rata to the share of the
    # payment refunded), so the operator can see why the balance fell by more than the
    # refund. "0.00" for a payment that carried no bonus; null while the refund is in flight,
    # because the clawback is written with the ledger entry and not before.
    bonus_clawed_back_inr: Decimal | None
    # The credit held off the client's balance for this refund until it processes, so it
    # cannot be spent meanwhile (`billing/refund_hold`). Null once the refund is on the
    # ledger, and for a claim made before refunds were held.
    set_aside_inr: Decimal | None
    processing_days: int


def refund_confirmation(tenant_id: UUID, payment_id: str) -> str:
    """The `X-Confirm-Action` a refund demands, bound to the client AND the payment, so a
    confirmation captured for one refund cannot be replayed against another."""
    return f"refund_payment:{tenant_id}:{payment_id}"


@refund_router.post(
    "",
    response_model=RefundOut,
    openapi_extra=permission_meta("admin:tenants"),
    summary="Refund a captured payment — provider refund + a compensating ledger entry",
    description=(
        "Issues a refund at the provider and records it as a compensating credit_ledger "
        "entry (append-only, negative delta). Idempotent on a derived key so a double "
        "click issues one refund. Omit amount_inr for the whole payment, or send a smaller "
        "amount for a partial refund; either is refused past the payment's unspent credit. "
        "Needs `X-Confirm-Action: refund_payment:<tenant_id>:<payment_id>` "
        "and a fresh second factor."
    ),
)
async def issue_tenant_refund(
    tenant_id: UUID,
    payload: RefundIn,
    request: Request,
    principal: RefundWrite,
    step_up: StepUpGate,
    x_confirm_action: Annotated[str | None, Header()] = None,
) -> RefundOut:
    """Refund one payment: provider call FIRST (no DB lock across it), then the ledger.

    Order is the correctness argument, and it mirrors `_create_order_once`:

    1. Resolve the amount — a full refund is the top-up recorded for this payment, read
       from the ledger, so an operator need not retype it and cannot fat-finger it.
    2. CLAIM the refund and COMMIT the claim (`claim_refund`), which is where both ceilings
       (the payment and its unspent credit) are enforced, and the refund's credit is set
       aside in the same transaction so it cannot be spent while the refund processes
       (`billing/refund_hold`). It has to be a committed row rather than a read, because
       the act it guards happens after the transaction ends — see below.
    3. `issue_refund` calls the provider OUTSIDE any transaction (BACKEND-PATTERNS §5).
       If it raises, the claim this request took is RELEASED and its set-aside credit
       given back: no money moved, so nothing may go on counting against what the client
       can still be refunded or spend.
    4. Only if the provider reports the refund already PROCESSED do we write the
       compensating entry now (`credit_refund`, idempotent on the refund id). Otherwise
       the `refund.processed` webhook writes it — same single writer, deduped on the same
       ref, so the entry lands exactly once whichever path gets there first.

    **WHY STEP 2 IS A COMMITTED ROW AND NOT THE LEDGER READ IT REPLACES.** This route used
    to read the refunds already on `credit_ledger` under `lock_tenant_credits` and call
    that "the check half of a check-then-write". It was not: `pg_advisory_xact_lock` is
    released by COMMIT, and the transaction ended at the `async with` before the provider
    was called. Two operators refunding ₹2,000 and ₹1,000 against a ₹2,500 top-up at the
    same moment both read "nothing refunded yet", both passed, and both issued a provider
    refund — ₹500 the client never paid, as two entries an append-only ledger cannot take
    back. `billing/payments.claim_refund` carries the whole argument and migration
    `c4b8e91d7a05` carries why neither an advisory lock nor a Redis lease can span a
    vendor call.

    Audited on the operator's issuance regardless of whether the entry landed here, because
    the privileged act is asking for the refund; the system-actor `credit.refund` audit
    that `credit_refund` writes records the money movement separately.
    """
    async with tenant_session(tenant_id) as session:
        if not await tenant_exists(session, tenant_id):
            raise ProblemError.not_found("Business")
        existing_topup = await find_topup(session, tenant_id=tenant_id, ref=payload.payment_id)
        if existing_topup is None:
            # We only refund money we recorded arriving. Refunding a payment with no top-up
            # row would be a compensating entry against nothing — an ops error, not a route.
            raise ProblemError.not_found("Payment")
        topup_amount = existing_topup.amount_inr
        topup_entry_id = existing_topup.entry_id

    # Money back is an operator act with a second factor (D-699), bound to this payment.
    step_up.require(x_confirm_action, refund_confirmation(tenant_id, payload.payment_id))

    amount = payload.amount_inr if payload.amount_inr is not None else topup_amount
    if amount <= 0:
        raise ProblemError.business_rule(
            "invalid_refund_amount",
            "A refund amount must be positive.",
            remediation="Send a positive amount, or omit it to refund the whole payment.",
        )

    # BOTH CEILINGS ARE ON THE TOTAL, NOT ON THIS REQUEST — the payment itself and the part
    # of it the client has not spent (D-699) — and both are enforced by a COMMITTED CLAIM
    # rather than by a read (`claim_refund`, and the docstring above for why the read could
    # not hold it). A repeat of an amount whose refund is still in flight comes back
    # `claimed=False` and is let through as the replay it is: it carries that refund's
    # idempotency key, so it can only collapse onto it. Once that refund has processed, the
    # same amount again is a new claim with a new key.
    async with tenant_session(tenant_id) as session:
        claim = await claim_refund(
            session,
            tenant_id=tenant_id,
            payment_id=payload.payment_id,
            amount_inr=amount,
            payment_total_inr=topup_amount,
            topup_entry_id=topup_entry_id,
        )

    try:
        refund = await issue_refund(
            tenant_id=tenant_id,
            payment_id=payload.payment_id,
            amount_inr=amount,
            idempotency_key=claim.refund_key,
        )
    except ProblemError as failed:
        # A definitive refusal fails the attempt: it stops counting against the ceiling and
        # the next attempt derives a new key, because the provider may answer this one
        # with the failure. A replay is released only on the provider's own refusal of the
        # key (`refund_rejected`): a refusal raised before the request left us (no
        # connection, payments not configured) says nothing about the request that took
        # the claim, which may have created a refund. A claim already bound to a refund
        # is never released here. An outcome that may have moved money
        # (`REFUND_MAY_HAVE_MOVED_CODES`) keeps the claim and its key, the documented
        # safe retry.
        if failed.code not in REFUND_MAY_HAVE_MOVED_CODES and (
            claim.claimed or failed.code == REFUND_REJECTED_CODE
        ):
            async with tenant_session(tenant_id) as session:
                await release_refund_claim(
                    session, tenant_id=tenant_id, refund_key=claim.refund_key, only_unbound=True
                )
        raise
    async with tenant_session(tenant_id) as session:
        await bind_refund_claim(
            session, tenant_id=tenant_id, refund_key=claim.refund_key, refund_id=refund.refund_id
        )
    ip = client_request_ip(request)

    recorded = False
    balance_inr: Decimal | None = None
    bonus_clawed_back_inr: Decimal | None = None
    if refund.is_processed:
        event = RefundEvent(
            refund_id=refund.refund_id,
            payment_id=refund.payment_id,
            tenant_id=tenant_id,
            amount_inr=amount,
            currency=SUPPORTED_CURRENCY,
        )
        async with tenant_session(tenant_id) as session:
            result = await credit_refund(session, refund=event, ip=ip)
        recorded = result.recorded
        balance_inr = to_paise(result.balance.amount_inr)
        bonus_clawed_back_inr = to_paise(result.bonus_clawed_back_inr)

    async with tenant_session(tenant_id) as session:
        hold = (
            None
            if recorded
            else await open_refund_hold(
                session, tenant_id=tenant_id, key=claim_hold_key(claim.refund_key)
            )
        )
        await write_audit(
            session,
            action="refund.issued",
            actor=principal,
            tenant_id=tenant_id,
            object_type="credit_ledger",
            object_id=refund.refund_id,
            ip=ip,
            summary={
                "source": PROVIDER,
                "refund_ref": refund.refund_id,
                "payment_ref": refund.payment_id,
                "amount_inr": str(to_paise(amount)),
                "reason": payload.reason,
                "status": refund.status,
            },
        )
    log.info(
        "razorpay_refund_issued",
        extra={"tenant_id": str(tenant_id), "refund_id": refund.refund_id, "recorded": recorded},
    )
    return RefundOut(
        refund_id=refund.refund_id,
        payment_id=refund.payment_id,
        amount_inr=to_paise(amount),
        recorded=recorded,
        balance_inr=balance_inr,
        bonus_clawed_back_inr=bonus_clawed_back_inr,
        set_aside_inr=None if hold is None else to_paise(hold.amount_inr),
        processing_days=REFUND_PROCESSING_DAYS,
    )


__all__ = [
    "INTENT_ROUTE",
    "CheckoutCallbackOut",
    "CreditPackOut",
    "CreditPacksOut",
    "RefundOut",
    "TopUpCapabilityOut",
    "TopUpIntentOut",
    "refund_confirmation",
    "refund_router",
    "router",
    "webhook_router",
]
