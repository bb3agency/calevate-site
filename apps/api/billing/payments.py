"""Razorpay prepaid top-ups — the half of the integration that is OURS (D-34/D-98).

The self-serve motion needs a way to pay that does not involve someone in ops reading
a UTR off a bank statement (`billing/credit_routes.py`, which stays exactly as it is
for NEFT/UPI). This module is the machine version of that same act: a payment the
provider tells us about becomes one `credit_ledger` entry.

THE WIRE CONTRACT, AND WHERE EACH FACT COMES FROM (D-699)
---------------------------------------------------------
Every fact below was read from Razorpay's own documentation on 9 Oct 2026, at
`https://razorpay.com/docs/build/llm-docs/<path>.md` (VERIFIED-VENDOR-DOCS). Until D-699
they were REPORTED from search summaries, because `razorpay.com` was egress-blocked from
the machine that wrote them; the docs host is reachable now and every one held.

- Webhook signature: header `X-Razorpay-Signature`, the HMAC-SHA256 hex digest of the RAW
  request body keyed with the WEBHOOK secret; "Do not parse or cast the webhook request
  body" (`webhooks/validate-test.md`). Duplicates are expected; the header
  `x-razorpay-event-id` is unique per event (same page). A non-2xx or no answer within 5
  seconds is a failure, retried with exponential backoff for 24 hours, after which the
  webhook is disabled (`webhooks/best-practices.md`).
- Payload: `{"event", "payload": {"payment": {"entity": {...}}}}`; `order.paid` also carries
  `payload.order.entity` (`webhooks/payments.md`, `webhooks/orders.md`). `amount` is an
  integer in the currency subunit (paise). `notes` is an object when set and an EMPTY ARRAY
  `[]` when not, in every sample.
- Payment states `created`, `authorized`, `captured`, `refunded`, `failed`
  (`api/payments/entity.md`). Auto-capture of every payment authorised within 3 days is the
  account default, and a payment left uncaptured past the window is refunded by Razorpay
  (`payments/payments/capture-settings.md`). We rely on auto-capture and never capture via
  the API; `payment.authorized` only moves the client's screen to "verifying".
- Checkout callback signature: `hmac_sha256(order_id + "|" + razorpay_payment_id,
  key_secret)`, compared on the server against the order id WE hold
  (`payments/payment-gateway/web-integration/standard/integration-steps.md` §1.5).
- Orders: `POST /v1/orders` with `amount`, `currency`, `receipt` (max 40 characters) and
  `notes` (max 15 pairs of 256 characters); the response carries `id` (same page, §1.1).
- Refunds: `POST /v1/payments/:id/refund`, `amount` in paise (omitted = full), `speed`
  `normal` (5-7 working days) by default; header `X-Refund-Idempotency`, at least 10
  characters of letters, digits, `-` and `_`; a request still in progress answers 409
  (`api/refunds/create-normal.md`, `api/refunds/normal-refunds-idempotent.md`). Refund
  states `pending`, `processed`, `failed` (`api/refunds/entity.md`); events `refund.created`,
  `refund.processed`, `refund.failed`, `refund.speed_changed` (`webhooks/refunds.md`).
- Auth: HTTP Basic `key_id:key_secret` against `https://api.razorpay.com/v1`
  (`api/authentication.md`, `api/orders/create.md`).

The tenant a payment belongs to is read from `notes.whyb_tenant_id`, which we put on
the order when we create it and on the Checkout options, and is then checked against OUR
record of the order (`billing/payment_objects.py`): a captured amount that differs from
what we asked the order for is refused, whatever the notes say.

`PROVIDER_CREATES_ORDERS` is a claim about CODE (an adapter exists here);
`PaymentCapability.creates_orders` is a claim about THIS DEPLOYMENT (the adapter AND the
API secret). `payment_capability()` is the one selector every surface asks, and it also
refuses a key from the wrong mode (`payment_mode_problem`). No Razorpay client library is
added (hard rule 9): the adapter is `httpx` against the documented paths.

WHAT IS OURS, AND IS FINISHED
-----------------------------
- **Idempotency on the provider's payment id.** Every payment provider replays: on
  their retry schedule, on our 5xx, and on a manual redelivery from their dashboard.
  The permanent key for "this money arrived once" is the payment id, so it is the
  ledger's `ref` — the same argument `credit_routes` makes about a bank UTR, and the
  same one `charge_for_call` makes about a call id. A `webhook_inbox_events` claim
  sits in front of it as a cheap first line, but the inbox is not the guarantee: it is
  keyed per delivery and can be swept, while a ledger row is forever.
- **The lock is taken before the lookup.** `lock_tenant_credits` covers the whole
  check-then-write, because two concurrent deliveries of one payment would otherwise
  both read "not credited yet" and both append (billing/service.py's module docstring
  spells out why a row lock is not a substitute). The lookup itself is
  `billing.service.find_topup`, which takes that same lock a second time rather than
  trusting its caller to have taken it first — one query, one lock discipline, shared
  with the manual UTR route.
- **`record_entry` is the only writer.** No hand-rolled INSERT: append-only,
  balance-carrying and audited is a property of that function, not of this one.
- **Money is Decimal end to end** (hard rule 7), in BOTH directions, through exactly two
  functions: `paise_to_inr` inbound and `inr_to_paise` outbound. Neither rounds. Paise
  are divided by an integer 100 in Decimal arithmetic, which is exact; rupees are
  multiplied by it and REFUSED if the product has a fractional part. A float on either
  path is refused, never rounded — `2500.10` through a binary float and back is how a
  paise-level dispute starts.
- **The intent is idempotent on a key WE derive** (`topup_receipt`), not on a header the
  browser chooses, so a second click cannot mint a second order. The argument, and why
  it is not a third answer, is on that function.

Where an order is recorded: `razorpay_object_routes` (D-699) holds the tenant, purpose and
amount of every order we create, because a webhook needs both the tenant and the amount
WE asked for before it may credit anything. It records no payment state: the ledger is the
durable record of money, and `topup_attempts` the narrative a client's screen reads.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final, Literal
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.billing.credit_packs import (
    PACK_BONUS_CLAWBACK_META_KIND,
    PACK_BONUS_META_KIND,
    CreditPack,
    pack_paid_for,
)
from apps.api.billing.dispute_hold import OPEN_STATES
from apps.api.billing.first_payment import alert_payment_reversed, on_payment_credited
from apps.api.billing.lots import split_meta
from apps.api.billing.rates import MONEY_Q, ROUNDING
from apps.api.billing.refund_hold import (
    CLAIM_HOLD_REF_PREFIX,
    OPEN_HOLDS_SQL,
    OpenRefundHold,
    claim_hold_key,
    dashboard_hold_key,
    hold_refund,
    open_refund_hold,
    release_refund_hold,
    settle_refund_hold,
)
from apps.api.billing.service import (
    Balance,
    apply_credit_to_lots,
    find_entry_by_ref,
    find_topup,
    get_balance,
    lock_tenant_credits,
    purchase_lot_of_entry,
    rate_card_at,
    record_entry,
    remove_credit_from_lots,
    to_paise,
)
from apps.api.compliance.audit import write_audit
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.settings import get_settings
from apps.api.db.base import uuid7
from apps.api.reliability.service import body_hash

log = get_logger(__name__)

PROVIDER: Final[Literal["razorpay"]] = "razorpay"

# The header Razorpay signs webhooks with: HMAC-SHA256 hex of the RAW body, keyed with the
# webhook secret (`webhooks/validate-test.md`, 9 Oct 2026).
SIGNATURE_HEADER: Final = "X-Razorpay-Signature"
# Unique per event; Razorpay's own recommended dedupe key for a redelivered webhook
# (`webhooks/validate-test.md` "Idempotency", 9 Oct 2026).
EVENT_ID_HEADER: Final = "X-Razorpay-Event-Id"

# The events that ADD credit to a wallet, both carrying `payload.payment.entity`
# (`webhooks/payments.md`, `webhooks/orders.md`, 9 Oct 2026). `order.paid` also carries the
# order entity. Whichever of the two arrives first credits; the other is a replay of the
# same payment id.
CAPTURED_EVENT: Final = "payment.captured"
ORDER_PAID_EVENT: Final = "order.paid"
CREDIT_EVENTS: Final = frozenset({CAPTURED_EVENT, ORDER_PAID_EVENT})

# The bank approved the payment and it awaits capture. It moves no money here: auto-capture
# follows, and the client's screen shows "verifying" meanwhile.
AUTHORIZED_EVENT: Final = "payment.authorized"

# A payment attempt that failed. It moves NO money, so nothing is credited; the attempt
# row is marked and, for an auto-recharge, the failure is counted.
PAYMENT_FAILED_EVENT: Final = "payment.failed"

# The definitive final state of a refund. `refund.created` is only the initiation and may
# still fail, so the ledger waits for `processed`, where the money has moved. A
# `refund.failed` releases the claim it held (`webhooks/refunds.md`, 9 Oct 2026).
REFUND_PROCESSED_EVENT: Final = "refund.processed"
REFUND_FAILED_EVENT: Final = "refund.failed"
# A refund was created ("Triggered when a refund is created", razorpay.com/docs/webhooks/
# refunds, read 18 Dec 2026). It moves no money; for a refund made on the Razorpay
# dashboard it is the first we hear of it, so its credit is set aside then
# (`refund_hold`). A refund we asked for was set aside when it was claimed.
REFUND_CREATED_EVENT: Final = "refund.created"

# Recurring-payment token states (`api/payments/recurring-payments/webhooks.md`,
# 9 Oct 2026). Their payload is `payload.token.entity` and carries NO notes, so the
# tenant is resolved through `razorpay_object_routes`.
TOKEN_EVENTS: Final = frozenset(
    {"token.confirmed", "token.rejected", "token.cancelled", "token.paused"}
)

# Disputes (`webhooks/disputes.md`, 9 Oct 2026). Payload: `payload.payment.entity` and
# `payload.dispute.entity`.
DISPUTE_EVENTS: Final = frozenset(
    {
        "payment.dispute.created",
        "payment.dispute.won",
        "payment.dispute.lost",
        "payment.dispute.closed",
        "payment.dispute.under_review",
        "payment.dispute.action_required",
    }
)

#: The events to tick in the Razorpay dashboard for this webhook, in one place so the
#: runbook, the admin status page and the handler cannot disagree.
SUBSCRIBED_EVENTS: Final[tuple[str, ...]] = (
    AUTHORIZED_EVENT,
    CAPTURED_EVENT,
    PAYMENT_FAILED_EVENT,
    ORDER_PAID_EVENT,
    REFUND_CREATED_EVENT,
    REFUND_PROCESSED_EVENT,
    REFUND_FAILED_EVENT,
    *sorted(TOKEN_EVENTS),
    *sorted(DISPUTE_EVENTS),
)

# The key our checkout attaches to the order's `notes`, carrying the tenant through
# the provider and back. It is prefixed because `notes` is a shared free-form map.
NOTES_TENANT_KEY: Final = "whyb_tenant_id"

# The key carrying which prepaid PACK a payment was for, so the receiver can grant the
# volume bonus (`billing/credit_packs.py`) attributable to a captured payment and nothing
# else. Optional: a plain top-up (no pack) carries no such note and grants no bonus.
NOTES_PACK_KEY: Final = "whyb_pack_id"

#: Orders, refunds and mandates made before the rename carry these keys with the old
#: prefix, and Razorpay repeats a mandate's notes on every later charge against it, so a
#: reader that only knew the new keys would leave those payments without an account.
LEGACY_NOTES_PREFIX: Final = "calevate_"


def note(notes: object, key: str) -> Any:
    """`notes[key]`, or the same key under the prefix used before the rename."""
    if not isinstance(notes, dict):
        return None
    value = notes.get(key)
    if value is None:
        value = notes.get(LEGACY_NOTES_PREFIX + key.removeprefix("whyb_"))
    return value


# The ledger is INR (hard rule 7). A payment in any other currency is refused rather
# than converted: an fx rate applied at credit time is a number nobody can reproduce.
SUPPORTED_CURRENCY: Final = "INR"

PAISE_PER_RUPEE: Final = Decimal(100)

# --- the vendor's control plane (module docstring for the sources) ---------------
#
# `https://api.razorpay.com/v1/...` with HTTP Basic auth (`api/authentication.md`,
# `api/orders/create.md`, 9 Oct 2026). The version is PINNED in the path: a v2 migration
# is a diff in this module with a test beside it, not a response that changes shape under
# a running deployment.
BASE_URL: Final = "https://api.razorpay.com"
API_VERSION_PATH: Final = "/v1"
ORDERS_PATH: Final = "/orders"

# `POST /v1/payments/:id/refund` (`api/refunds/create-normal.md`, 9 Oct 2026).
PAYMENTS_PATH: Final = "/payments"
REFUND_PATH_SUFFIX: Final = "/refund"

# At least 10 characters of letters, digits, `-` and `_`; the retried body must be
# identical (`api/refunds/normal-refunds-idempotent.md`, 9 Oct 2026). We derive the value
# rather than let a caller choose it, so a second click cannot issue a second refund.
REFUND_IDEMPOTENCY_HEADER: Final = "X-Refund-Idempotency"

# `normal` is Razorpay's default speed, 5-7 working days (`api/refunds/create-normal.md`).
# An instant refund carries a fee; what a client is promised is the amount, not the hours.
REFUND_SPEED: Final = "normal"

# How long a refund takes to reach the client, quoted on the refund confirmation and on
# `/legal/refunds`: the upper end of Razorpay's 5-7 working days for a normal refund.
REFUND_PROCESSING_DAYS: Final = 7

# We do not send Razorpay's SDK user agent: claiming to be a library we are not makes a
# vendor's support answer the wrong question.
USER_AGENT: Final = "Whyb/1.0 (+https://whybvoice.com)"

# One order creation sits inside a client request, so the budget is a human's patience.
ORDER_TIMEOUT_S: Final = 8.0

# `receipt` is at most 40 characters (`api/orders/create.md`, 9 Oct 2026). We stay inside
# it: a receipt truncated by the vendor would stop being the key we derived.
RECEIPT_MAX_LEN: Final = 40
RECEIPT_PREFIX: Final = "whv"

# How long two identical top-up requests from one tenant are treated as ONE.
# The argument is on `topup_receipt`; the number is "longer than a double-click and a
# retry, shorter than a change of mind".
INTENT_REPLAY_WINDOW: Final = timedelta(minutes=15)

# --- the capability seam -------------------------------------------------------
#
# Mirrors `workers/sheets_sync.get_sheets_transport` / `sheets_delivery_available`:
# a config-named provider, ONE selector, and authored reason codes — never vendor prose.

# A provider name with no adapter behind it. Suffixed with the name in the reason so an
# alert says which one was expected; the name is OUR config, not vendor text.
PROVIDER_NOT_IMPLEMENTED_REASON: Final = "provider_not_implemented"
NO_PROVIDER_REASON: Final = "no_payment_provider"
NO_KEY_REASON: Final = "no_publishable_key"
NO_WEBHOOK_SECRET_REASON: Final = "no_webhook_secret"
# Not a refusal of PAYMENT — a deployment without the API secret can still take a
# webhook and credit a wallet. It refuses only the ORDER, which is why it rides on
# `creates_orders` and never on `available`.
NO_API_SECRET_REASON: Final = "no_api_secret"
# The key id belongs to the other Razorpay mode, or a test key on production (D-699).
MODE_MISMATCH_REASON: Final = "payment_mode_mismatch"
TEST_MODE_IN_PRODUCTION_REASON: Final = "test_mode_in_production"

# The key-id prefix of each mode. REPORTED, NOT VERIFIED: Razorpay's docs (read 9 Oct
# 2026: `api/authentication.md`, `payments/dashboard/account-settings/api-keys.md`) say
# keys are generated per mode but print no prefix. A key that matches neither prefix is
# refused, so a wrong guess fails closed and is seen at the test-mode rehearsal
# (`runbooks/topup-payments.md`), where the founder reads the real key off the dashboard.
KEY_ID_PREFIX: Final = {"test": "rzp_test_", "live": "rzp_live_"}


def payment_mode_problem() -> str | None:
    """Why this deployment's Razorpay mode is unusable, or None.

    Two rules: the key id must belong to the configured mode, and production may only run
    `live`. With no mode configured, a production deployment is refused (it must say which
    keys it holds) and any other deployment is allowed, which is what tests and local
    development run on.
    """
    settings = get_settings()
    mode = settings.razorpay_mode
    key_id = settings.razorpay_key_id or ""
    if settings.app_env == "prod" and (mode != "live" or key_id.startswith(KEY_ID_PREFIX["test"])):
        return TEST_MODE_IN_PRODUCTION_REASON
    if mode is not None and not key_id.startswith(KEY_ID_PREFIX[mode]):
        return MODE_MISMATCH_REASON
    return None


# Is there an order-creation adapter IN THIS REPOSITORY? Yes, since D-98:
# `RazorpayOrders.create_order`, a real `POST /v1/orders`.
#
# It is a CONSTANT rather than a comment so the claim is greppable and testable — the
# same device `rates.ENGINE_REPORTS_TTS_MODEL` uses for the vendor question it is
# waiting on. It is NOT a statement that any deployment can create an order: that is
# `PaymentCapability.creates_orders`, which also requires the API secret and is False
# everywhere today. Flipping this one was never a config change and still is not.
PROVIDER_CREATES_ORDERS: Final = True


def razorpay_api_secret() -> str | None:
    """The private key half of the Razorpay pair, or None. THE only read of it.

    `razorpay_key_id` is the public half the browser may see; this one never leaves the
    server, which is why the two are separate `Settings` fields and why this accessor
    exists rather than every caller reading the field.

    A PLAIN ATTRIBUTE READ, AND IT USED TO BE A `getattr` WITH A DEFAULT. The comment
    above it said, in bold, "THIS FIELD DOES NOT EXIST ON `Settings` YET" and drew the
    consequence: that `razorpay_api_secret()` returns None on every deployment and no
    order can ever be created. `razorpay_key_secret` was declared in
    `whyb_shared.config` IN THE SAME COMMIT that wrote that sentence, so the module
    has been describing a blocker that was already closed — while the `getattr` silently
    turned any future rename or typo of the field name into "no payment provider
    configured" rather than into a red type check. What IS still true is operational and
    lives where operational facts belong: no Razorpay account is provisioned, so
    `RAZORPAY_KEY_SECRET` is unset everywhere and `creates_orders` is False everywhere —
    `PaymentCapability` reports that, and `runbooks/topup-payments.md` documents it.

    Empty string collapses to None: an env var set to `""` is an operator who meant to
    unset it, and treating it as a credential would send `Basic <id>:` to a payment
    provider and get an opaque 401 back.
    """
    return get_settings().razorpay_key_secret or None


@dataclass(frozen=True, slots=True)
class PaymentCapability:
    """What this deployment can actually do about money, as one answer.

    `reason` is non-None exactly when `available` is False, and it is an AUTHORED code
    — it names our own configuration state, never a vendor's error string.
    """

    available: bool
    provider: str | None = None
    reason: str | None = None
    # Can THIS DEPLOYMENT create a provider-side order? Adapter (`PROVIDER_CREATES_ORDERS`)
    # AND secret (`razorpay_api_secret`). Still False everywhere today, because no
    # Razorpay account has been provisioned. Carried on the capability rather than read
    # separately so a caller cannot conclude "payments work" and then assume "so an order
    # exists" — the two are one lookup and one object.
    creates_orders: bool = False
    # Non-None exactly when `available` is True and `creates_orders` is False. A separate
    # field from `reason` because they answer different questions and collapsing them
    # would make "why can I not pay" and "why is there no order" indistinguishable in an
    # alert. AUTHORED, logged, never returned.
    orders_reason: str | None = None


def payment_capability() -> PaymentCapability:
    """THE selector. Every payment surface asks this and nothing re-reads settings.

    Unset provider ⇒ this deployment takes no online payments. That is the default and
    it is the truth today. An unknown name ⇒ `provider_not_implemented`, loudly, rather
    than a surface that looks configured and refuses after the click.

    A known provider still needs its credentials, and they are checked HERE so that
    "payments are available" cannot mean one thing to the intent route and another to
    the receiver. Both are required together on purpose: a key id with no webhook secret
    is a deployment that could take money and could never credit it, which is the worst
    of the three states — money leaves the client and never reaches their wallet.
    """
    settings = get_settings()
    provider = (settings.payment_provider or "").strip().lower()
    if not provider:
        return PaymentCapability(available=False, reason=NO_PROVIDER_REASON)
    if provider != PROVIDER:
        return PaymentCapability(
            available=False,
            provider=provider,
            reason=f"{PROVIDER_NOT_IMPLEMENTED_REASON}:{provider}",
        )
    if not settings.razorpay_key_id:
        return PaymentCapability(available=False, provider=provider, reason=NO_KEY_REASON)
    if not settings.razorpay_webhook_secret:
        return PaymentCapability(
            available=False, provider=provider, reason=NO_WEBHOOK_SECRET_REASON
        )
    mode_problem = payment_mode_problem()
    if mode_problem is not None:
        return PaymentCapability(available=False, provider=provider, reason=mode_problem)
    # The order half is a SEPARATE credential and therefore a separate answer. A
    # deployment that can verify webhooks but holds no API secret is perfectly coherent
    # — it credits payments taken elsewhere — so this must never pull `available` down.
    creates_orders = PROVIDER_CREATES_ORDERS and razorpay_api_secret() is not None
    return PaymentCapability(
        available=True,
        provider=provider,
        creates_orders=creates_orders,
        orders_reason=None if creates_orders else NO_API_SECRET_REASON,
    )


def online_payments_available() -> bool:
    """The boolean a caller wants. Deliberately the SAME selector every other caller
    uses rather than a second read of the same settings — a screen that decided for
    itself whether payment works would eventually disagree with the route behind it,
    and the disagreement reads as "it offered me a payment and then refused it"."""
    return payment_capability().available


def payments_not_configured(reason: str | None) -> ProblemError:
    """The ONE refusal, so every surface says the same thing in the same shape.

    RFC-9457: the machine code is the LAST SEGMENT of `type` and there is no `code` key.
    `reason` is OUR authored state and is logged, never returned — a client cannot act
    on "no_webhook_secret" and telling them which of our secrets is missing is an
    internals leak (user-safe messages, no internals).
    """
    log.warning("payments_unavailable", extra={"reason": reason or "unknown"})
    return ProblemError(
        kind="dependency",
        code="payments_not_configured",
        title="Online payment is unavailable",
        detail="Your account cannot start an online payment.",
        remediation="Contact us to pay by bank transfer instead.",
    )


@dataclass(frozen=True, slots=True)
class CapturedPayment:
    """OUR normalized shape. Nothing downstream of `extract_captured_payment` sees a
    vendor payload — the same discipline hard rule 2 imposes on the voice engine,
    applied here because a payment provider is just as replaceable."""

    payment_id: str
    tenant_id: UUID
    amount_inr: Decimal
    currency: str
    # Which prepaid pack this payment bought, if any (`notes.whyb_pack_id`). None for a
    # plain top-up. Carried as the raw id and resolved against the catalogue at credit time,
    # so a pack this build no longer offers resolves to "no bonus" rather than crashing.
    pack_id: str | None = None
    #: The order this payment paid, which `payment_objects.verify_order` checks the amount
    #: and tenant against. None for a payment made outside an order.
    order_id: str | None = None
    #: Paid with an international card. International payments are off on our account
    #: (a dashboard setting, `payments/international-payments/
    #: international-debit-credit-cards.md`); one arriving anyway is credited and alarmed.
    international: bool = False
    #: The recurring token a mandate's authorisation payment created.
    token_id: str | None = None


@dataclass(frozen=True, slots=True)
class TopUpResult:
    entry_id: UUID
    balance: Balance
    # False = this payment id was already on the ledger and nothing moved.
    recorded: bool
    # The bonus ledger entry granted for a pack, when this payment bought one and was a
    # fresh credit. None on a plain top-up or a replay. `balance` already reflects the
    # bonus — it is read after both entries land.
    bonus_entry_id: UUID | None = None
    bonus_inr: Decimal | None = None
    # On a REFUND: the pack bonus this refund took back (positive), or zero when the payment
    # carried no bonus. Read off the ledger on a replay, so it never says zero for a refund
    # whose clawback a previous call already wrote.
    bonus_clawed_back_inr: Decimal = Decimal("0")


def sign_webhook(*, secret: str, body: bytes) -> str:
    """The signature Razorpay would send over `body`."""
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify_signature(*, secret: str, body: bytes, signature: str | None) -> bool:
    """HMAC-SHA256 over the RAW body, hex, constant-time compared.

    **READ AT SOURCE** (D-98): `razorpay/utility/utility.py::verify_signature` on
    razorpay/razorpay-python is `hmac.new(key=secret, msg=body,
    digestmod=hashlib.sha256).hexdigest()` compared with `hmac.compare_digest`, and
    `verify_webhook_signature(body, signature, secret)` is a one-line delegation to it.
    The digest below is that, exactly.

    The header name and digest are documented (module docstring). Two
    properties hold regardless:

    - the comparison is `hmac.compare_digest`, so a wrong signature leaks no timing
      information about how much of it was right;
    - the body is the bytes as received. Re-serializing parsed JSON to verify it would
      compare a signature against something the sender never signed, and would pass or
      fail on key order.
    """
    if not signature:
        return False
    expected = sign_webhook(secret=secret, body=body)
    return hmac.compare_digest(signature.strip().encode(), expected.encode())


def verify_checkout_signature(
    *, key_secret: str, order_id: str, payment_id: str, signature: str | None
) -> bool:
    """The Checkout CALLBACK signature — a different scheme from the webhook above.

    After a successful Checkout the browser hands back `razorpay_order_id`,
    `razorpay_payment_id` and `razorpay_signature`. The signature is
    `HMAC-SHA256(order_id + "|" + payment_id)` keyed with the **`key_secret`** — NOT the
    webhook secret — hex, timing-safe compared (`integration-steps.md` §1.5, module
    docstring). Getting the secret wrong here is the classic bug:
    both secrets are opaque strings, so signing the callback with the webhook secret
    type-checks and fails only as a rejected genuine payment, which is why the two
    verifiers are separate functions naming the secret they take.

    The concatenation order is `order_id` THEN `payment_id`, separated by a literal `|`.
    Reversing them, or dropping the pipe, verifies nothing and rejects every real
    callback. `hmac.compare_digest` for the same timing reason as the webhook path.

    The caller passes the order id IT holds for this tenant, not merely the one the
    browser echoed — Razorpay's own guidance — so a forged `razorpay_order_id` cannot
    round-trip its own signature.
    """
    if not signature:
        return False
    message = f"{order_id}|{payment_id}".encode()
    expected = hmac.new(key_secret.encode(), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature.strip().encode(), expected.encode())


def paise_to_inr(amount: Any) -> Decimal:
    """An integer count of paise → rupees, exactly.

    `Decimal(int) / Decimal(100)` is exact for every paise value; `amount / 100` on a
    float is not, and `Decimal(float)` would import the error rather than reject it.
    So a non-integer amount is REFUSED (hard rule 7) — including a JSON float that
    happens to look whole, because by the time we see it the damage has been done.

    `bool` is checked before `int` on purpose: `True` is an `int` in Python and would
    otherwise credit one paisa.
    """
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise ProblemError.business_rule(
            "payment_amount_unrecognized",
            "The captured amount was not a whole number of paise.",
            remediation="Nothing was credited. Check the payment by hand before crediting it.",
        )
    if amount <= 0:
        raise ProblemError.business_rule(
            "payment_amount_unrecognized",
            "The captured amount was not a positive number of paise.",
            remediation="A refund is a compensating entry, never a negative top-up.",
        )
    return Decimal(amount) / PAISE_PER_RUPEE


def inr_to_paise(amount_inr: Decimal) -> int:
    """Rupees → an integer count of paise, exactly, or a refusal. **The single most
    dangerous line in this integration**, so it is one function with one caller-visible
    behaviour and a test at every boundary.

    Hard rule 7 in the outbound direction. Three properties, each of which is a way this
    has gone wrong somewhere before:

    1. **A float is REFUSED, never converted.** `Decimal(2500.10)` is
       `2500.099999999999909050529822707176208496093750`, so importing a float here would
       import an error we can never see again. The signature says `Decimal` and mypy
       enforces it at every call site in this repository; the runtime check is still here
       because the response of a payment provider and the body of a request are the two
       places a type annotation is a promise rather than a guarantee. `bool` needs no
       separate test the way it does in `paise_to_inr` — `True` is an `int`, not a
       `Decimal`, so it is refused by the same line.
    2. **The multiplication is exact and the check is explicit.** `amount * Decimal(100)`
       is exact for every finite Decimal, and a fractional remainder means the caller
       asked for a fraction of a paisa — which is refused rather than rounded. The
       previous inline form, `int((amount * 100).to_integral_exact())`, LOOKED like it
       refused: `to_integral_exact` only SIGNALS `Inexact`, and the default decimal
       context has that trap off, so it silently rounds half-to-even. It was safe only
       because Pydantic happened to reject three-decimal input upstream — i.e. it was
       correct by accident, one validator away from a paisa going missing.
       `int()` on the result truncates, which is safe only because the line above has
       already proved there is nothing to truncate.
    3. **Zero and negatives are refused.** A refund is a compensating entry someone
       decides on (hard rule 4), never a negative order.

    NOT `to_paise()` first. Quantizing would ROUND ₹2,500.105 to ₹2,500.10 and then
    convert it happily; refusing is the whole point.
    """
    if not isinstance(amount_inr, Decimal):
        raise ProblemError.business_rule(
            "topup_amount_unrepresentable",
            "That amount could not be handled as an exact rupee value.",
            remediation='Send the amount as a decimal string, for example "2500.00".',
        )
    if not amount_inr.is_finite() or amount_inr <= 0:
        raise ProblemError.business_rule(
            "topup_amount_unrepresentable",
            "A top-up must be a positive rupee amount.",
            remediation="Enter an amount greater than zero.",
        )
    scaled = amount_inr * PAISE_PER_RUPEE
    if scaled != scaled.to_integral_value():
        raise ProblemError.business_rule(
            "topup_amount_unrepresentable",
            "That amount is finer than one paisa.",
            remediation="Round it yourself to two decimal places — we will not round it for you.",
        )
    return int(scaled)


def topup_receipt(
    *,
    tenant_id: UUID,
    amount_inr: Decimal,
    at: datetime,
    pack_id: str | None = None,
    after_paid: str | None = None,
) -> str:
    """The key for "this top-up request", derived by US. One string, three jobs.

    It is the provider's `receipt`, it is the `idempotency_records` key the intent route
    claims on, and it is the reference a client quotes on a bank transfer when this
    deployment cannot create an order at all. One string because they are one fact.

    WHY THIS IS NOT A THIRD ANSWER. This repository has already settled the two halves
    and they compose:

    * **What the key IS** — content-addressed over the request, exactly as
      `service.adjustment_ref` (D-87). A caller-minted key was rejected there for
      precisely the failure this must survive: a second CLICK mints a second key and the
      side effect happens twice. The amount goes through `to_paise` for the same reason
      it does there, so `2000` and `2000.00` are one key and not two.
    * **How a repeat is SERVED** — `reliability.claim_idempotency`, with the key derived
      server-side rather than read off a header. That is `crm.routes.call_back`'s
      pattern verbatim ("Idempotency keys off the CALL, not a client-supplied header …
      a double-click must not ring a customer twice even from two browser tabs"). A
      top-up simply has no natural durable id the way a call does, so D-87 supplies the
      material that `call_back` gets for free.

    THE WINDOW, AND ITS COST, STATED. `adjustment_ref` has no clock in it because two
    identical corrections of one entry really are one correction. A top-up is different:
    a client may legitimately pay ₹2,000 today and ₹2,000 again next week, and a timeless
    key would hand them back the order they already paid — which a checkout then refuses,
    because a paid order cannot be paid again. So the request is bucketed by
    `INTENT_REPLAY_WINDOW`. Inside one window an identical request is ONE request; across
    windows it is a new one.

    - A PAID order is never handed back. Razorpay allows no further payment on an order once
      it is `paid` and auto-refunds a late one (https://razorpay.com/docs/payments/orders/,
      read 5 Nov 2026), so a second top-up of the same amount inside one window would meet
      a checkout it cannot pay. The intent route therefore passes `after_paid` — the receipt
      of the captured attempt this key would otherwise replay — and gets the NEXT key in
      the chain. Two clicks after that payment still derive the same next key, so they
      still collapse into one new order.
    - `pack_id` is in the key: a pack and a free amount of the same value are two requests,
      and the replayed intent carries the pack the order was made for.
    - The failure at a bucket boundary: two clicks a second apart, straddling the floor,
      derive different keys and create two orders. That is the BENIGN direction — an
      extra unpaid order expires and costs nobody anything, while collapsing two genuine
      payments would cost a client a top-up. Chosen deliberately in that direction.

    Truncated to 32 hex characters (128 bits) so `whv_…` fits inside the vendor's
    40-character receipt limit with room to spare. It is a dedupe key, not a secret:
    a collision needs ~2^64 requests, and the value is never authenticated on.
    """
    window = int(at.timestamp()) // int(INTENT_REPLAY_WINDOW.total_seconds())
    digest = body_hash(
        {
            "tenant_id": str(tenant_id),
            # A STRING of the quantized decimal, never a float and never the raw Decimal:
            # `body_hash` would otherwise `str()` it and make "2000" and "2000.00" two keys.
            "amount_inr": str(to_paise(amount_inr)),
            "window": window,
            "pack_id": pack_id,
            "after_paid": after_paid,
        }
    )
    receipt = f"{RECEIPT_PREFIX}_{digest[:32]}"
    assert len(receipt) <= RECEIPT_MAX_LEN, "the receipt must survive the vendor intact"
    return receipt


@dataclass(frozen=True, slots=True)
class ProviderOrder:
    """OUR normalized order. Nothing above the adapter sees a vendor payload — the same
    discipline hard rule 2 imposes on the voice engine."""

    order_id: str
    receipt: str
    amount_paise: int


@dataclass(frozen=True, slots=True)
class ProviderRefund:
    """OUR normalized refund result. Nothing above the adapter sees a vendor payload."""

    refund_id: str
    payment_id: str
    amount_paise: int
    # The provider's own state string, normalized to lower-case. `processed` is terminal
    # and means the money moved; anything else means it has not yet, and the compensating
    # ledger entry waits for the `refund.processed` webhook rather than being written now.
    status: str

    @property
    def is_processed(self) -> bool:
        return self.status == "processed"


class RazorpayOrders:
    """`POST /v1/orders`. The one place this repository talks to Razorpay.

    Constructed per request from `razorpay_orders()`; a client may be injected, which is
    how every test in this repository exercises it — **no test may reach the real API,
    and there is no fallback that would let one.**

    Errors are OURS. The vendor's message is logged with its status and never forwarded:
    a client cannot act on Razorpay's prose, and hard rule 2's argument (a vendor string
    where every caller expects one of ours) applies to a payment provider for exactly the
    reason it applies to a voice engine — they are replaceable.
    """

    def __init__(
        self,
        *,
        key_id: str,
        key_secret: str,
        client: httpx.AsyncClient | None = None,
        base_url: str = BASE_URL,
        version_path: str = API_VERSION_PATH,
    ) -> None:
        self._auth = (key_id, key_secret)
        self._client = client
        self._base_url = base_url
        self._version_path = version_path

    async def _post_json(
        self, path: str, payload: dict[str, Any], *, extra_headers: dict[str, str] | None = None
    ) -> httpx.Response:
        """One authenticated JSON POST, with THE client lifecycle every call shares.

        Factored out of `create_order` so the refund path cannot grow a second, subtly
        different copy of the ownership rule (one way per problem): a client the caller
        injected is left OPEN for its owner, and a client this adapter built for itself is
        closed on every exit — success, refusal or transport failure — because
        `razorpay_orders()` injects nothing and every production call goes down that path,
        where a leaked pool is a file-descriptor outage at the worst moment. A transport
        failure becomes OUR `payment_provider_unreachable`, never a raw httpx error: the
        request budget (`ORDER_TIMEOUT_S`) sits inside a human's patience, and the vendor
        being slow must surface as our refusal rather than a browser hang.
        """
        headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
        if extra_headers:
            headers.update(extra_headers)
        client = self._client or httpx.AsyncClient(
            base_url=self._base_url, timeout=ORDER_TIMEOUT_S, headers=headers
        )
        try:
            # An injected client was built without these headers, so they are passed per
            # request too; httpx merges them over the client's own, so both lifetimes send
            # the same wire headers.
            return await client.post(path, json=payload, auth=self._auth, headers=headers)
        except httpx.HTTPError as exc:
            log.warning("razorpay_request_unreachable", extra={"error": type(exc).__name__})
            raise ProblemError(
                kind="dependency",
                code="payment_provider_unreachable",
                title="The payment provider did not respond",
                detail="We could not reach the payment provider just now.",
                remediation="Try again in a minute, or contact us to pay by bank transfer.",
            ) from exc
        finally:
            if self._client is None:
                await client.aclose()

    async def create_order(
        self, *, amount_inr: Decimal, receipt: str, notes: dict[str, str]
    ) -> ProviderOrder:
        """Create one order for one top-up, priced in whole paise.

        READ AT SOURCE for the request: path `V1 + "/orders"`, HTTP Basic with
        `(key_id, key_secret)`, `Content-Type: application/json`, and the body keys
        `amount` / `currency` / `receipt` / `notes` are the ones
        `razorpay/resources/order.py::create` documents in its own docstring.

        `payment_capture` is deliberately NOT sent. It is a fifth key their SDK names,
        and auto-capture is an account-level setting on the dashboard; sending our
        assumption would silently override whatever the operator configured, and a
        payment authorized-but-not-captured is money we do not hold and never credit
        (`CAPTURED_EVENT`). Leaving it out means the account decides, which is where that
        decision belongs.

        The order id arrives as `id` (`api/orders/create.md`, 9 Oct 2026). If it does
        not, this raises `payment_order_unreadable` rather than fabricating one.
        """
        amount_paise = inr_to_paise(amount_inr)
        payload = {
            "amount": amount_paise,
            "currency": SUPPORTED_CURRENCY,
            "receipt": receipt,
            # The tenant, put INTO the order rather than handed to a frontend and hoped
            # for. `extract_captured_payment` reads it back off the payment and from
            # nothing else, so this line is what makes a captured payment attributable.
            "notes": notes,
        }
        response = await self._post_json(f"{self._version_path}{ORDERS_PATH}", payload)

        if response.status_code >= 400:
            # No payload, no vendor prose, and NO RECEIPT either: the receipt is derived
            # from the tenant and the amount, and hard rule 6's habit is to log ids.
            log.warning("razorpay_order_rejected", extra={"status": response.status_code})
            raise ProblemError(
                kind="dependency",
                code="payment_provider_rejected",
                title="The payment provider refused this payment",
                detail="We could not start a payment for that amount.",
                remediation="Contact us to pay by bank transfer instead.",
            )

        try:
            body = response.json()
        except ValueError:
            body = None
        order_id = body.get("id") if isinstance(body, dict) else None
        if not isinstance(order_id, str) or not order_id.strip():
            log.warning("razorpay_order_unreadable", extra={"status": response.status_code})
            raise ProblemError(
                kind="dependency",
                code="payment_order_unreadable",
                title="The payment provider returned an unusable order",
                detail="We could not start a payment just now.",
                remediation="Try again in a minute, or contact us to pay by bank transfer.",
            )

        # The amount echo, checked when present. A MISMATCH is a money fact and is
        # refused; an ABSENT field is an unverified-shape fact and only logged, because
        # failing on it would make a working integration depend on a field name nobody
        # here has confirmed. Getting those two the wrong way round is how a shape guess
        # becomes an outage, or how a wrong amount becomes a dispute.
        echoed = body.get("amount") if isinstance(body, dict) else None
        if isinstance(echoed, int) and not isinstance(echoed, bool):
            if echoed != amount_paise:
                log.error("razorpay_order_amount_mismatch", extra={"order_id": order_id})
                raise ProblemError(
                    kind="dependency",
                    code="payment_order_amount_mismatch",
                    title="The payment provider priced this differently",
                    detail="The payment was set up for a different amount, so we stopped.",
                    remediation="Nothing has been charged. Contact us before trying again.",
                )
        else:
            log.info("razorpay_order_amount_not_echoed", extra={"order_id": order_id})

        return ProviderOrder(order_id=order_id.strip(), receipt=receipt, amount_paise=amount_paise)

    async def create_refund(
        self,
        *,
        payment_id: str,
        amount_inr: Decimal,
        notes: dict[str, str],
        idempotency_key: str,
    ) -> ProviderRefund:
        """Refund one captured payment, in whole paise. `POST /v1/payments/{id}/refund`.

        The request is documented (module docstring): `amount` in
        integer paise (a PARTIAL refund is a smaller amount; a full refund omits it, but we
        always send it so the amount is our decision and never inferred), `speed` = normal,
        `notes` carrying the tenant so `extract_refund` can attribute the `refund.processed`
        webhook exactly as `extract_captured_payment` does for a payment, and the
        `X-Refund-Idempotency` HEADER so a retry — ours or a double-click upstream — never
        issues a second refund at the provider. The key is DERIVED by the caller, min 10
        chars, never taken from a client.

        The response id arrives as `id` and the state as `status` (`api/refunds/entity.md`).
        If the id is unreadable this raises `refund_unreadable` rather than fabricating one:
        a made-up refund id would become a ledger `ref` that never dedupes against the
        webhook, so the compensating entry would land twice.
        """
        amount_paise = inr_to_paise(amount_inr)
        payload = {"amount": amount_paise, "speed": REFUND_SPEED, "notes": notes}
        path = f"{self._version_path}{PAYMENTS_PATH}/{payment_id}{REFUND_PATH_SUFFIX}"
        try:
            response = await self._post_json(
                path, payload, extra_headers={REFUND_IDEMPOTENCY_HEADER: idempotency_key}
            )
        except ProblemError as exc:
            # Only a failure to CONNECT proves the request never left us. A read timeout or
            # a dropped response can follow a refund the provider has already created.
            if isinstance(exc.__cause__, httpx.ConnectError | httpx.ConnectTimeout):
                raise
            raise _refund_outcome_unknown(payment_id) from exc

        if response.status_code >= 500:
            # A server error after the request arrived says nothing about whether the
            # refund was created; the same idempotency key makes a retry of it safe.
            raise _refund_outcome_unknown(payment_id)

        if response.status_code == 409:
            # "If a request is received while a prior request is still being processed,
            # the system will return a 409 Conflict" (`api/refunds/
            # normal-refunds-idempotent.md`, 9 Oct 2026). A refund may be moving, so the
            # claim must survive this (`REFUND_MAY_HAVE_MOVED_CODES`).
            log.warning("razorpay_refund_in_progress", extra={"payment_id": payment_id})
            raise ProblemError.conflict(
                "refund_in_progress",
                "This refund is already being processed by the payment provider.",
                remediation="Wait a minute and refresh; do not issue it again.",
            )
        if response.status_code >= 400:
            # No vendor prose forwarded, and the payment id is safe to log (it is an
            # identifier, not PII — hard rule 6 logs ids).
            log.warning(
                "razorpay_refund_rejected",
                extra={"status": response.status_code, "payment_id": payment_id},
            )
            raise ProblemError(
                kind="dependency",
                code=REFUND_REJECTED_CODE,
                title="The payment provider refused this refund",
                detail="We could not refund that payment.",
                remediation="Check the payment is refundable, or reconcile with the provider.",
            )

        try:
            body = response.json()
        except ValueError:
            body = None
        refund_id = body.get("id") if isinstance(body, dict) else None
        if not isinstance(refund_id, str) or not refund_id.strip():
            log.warning("razorpay_refund_unreadable", extra={"payment_id": payment_id})
            raise ProblemError(
                kind="dependency",
                code="refund_unreadable",
                title="The payment provider returned an unusable refund",
                detail="The refund may or may not have started, so we stopped.",
                remediation="Reconcile with the provider before trying again.",
            )

        # The amount echo, checked when present, refused on a mismatch — the same money
        # discipline `create_order` applies: a refund for a different amount than we asked
        # is a money fact, while an absent echo is only an unverified-shape fact.
        echoed = body.get("amount") if isinstance(body, dict) else None
        if isinstance(echoed, int) and not isinstance(echoed, bool) and echoed != amount_paise:
            log.error("razorpay_refund_amount_mismatch", extra={"refund_id": refund_id})
            raise ProblemError(
                kind="dependency",
                code="refund_amount_mismatch",
                title="The payment provider refunded a different amount",
                detail="The refund was for a different amount, so we stopped.",
                remediation="Reconcile with the provider before recording anything.",
            )

        raw_status = body.get("status") if isinstance(body, dict) else None
        status = raw_status.strip().lower() if isinstance(raw_status, str) else "created"
        return ProviderRefund(
            refund_id=refund_id.strip(),
            payment_id=payment_id,
            amount_paise=amount_paise,
            status=status,
        )


#: `create_refund`'s refusals that follow a 2xx from the provider: a refund exists
#: (`refund_amount_mismatch`) or may (`refund_unreadable`). Its claim on the refund ceiling
#: must survive them, where a refusal that proves nothing was refunded releases it.
#: The provider's own 4xx refusal of a refund request: the one answer to an idempotency key
#: that proves no refund was made under it.
REFUND_REJECTED_CODE: Final = "refund_rejected"

REFUND_MAY_HAVE_MOVED_CODES: Final[frozenset[str]] = frozenset(
    {"refund_unreadable", "refund_amount_mismatch", "refund_in_progress", "refund_outcome_unknown"}
)


def _refund_outcome_unknown(payment_id: str) -> ProblemError:
    """The refund request reached the provider (or may have) and no answer came back.

    A retry with the same `X-Refund-Idempotency` key and body "if you don't receive a
    response" is the vendor's documented recovery (razorpay.com/docs/api/refunds/
    normal-refunds-idempotent, read 26 Oct 2026; the key's lifetime is not stated), and the
    same amount derives the same key here.
    """
    log.warning("razorpay_refund_outcome_unknown", extra={"payment_id": payment_id})
    return ProblemError(
        kind="dependency",
        code="refund_outcome_unknown",
        title="The payment provider did not confirm this refund",
        detail="The refund may or may not have started.",
        remediation=(
            "Check the payment on the provider's dashboard, or retry with the same amount: "
            "the provider treats it as the same refund request."
        ),
    )


def refund_idempotency_key(*, payment_id: str, amount_inr: Decimal, attempt: int = 0) -> str:
    """The `X-Refund-Idempotency` value, derived by US over (payment, amount, attempt).

    Content-addressed like `topup_receipt`/`adjustment_ref`: the same refund asked for
    twice derives the same key, so a double-click or an operator retry issues ONE refund
    at the provider. While one refund of an amount is in flight, a second of the same amount
    collapses onto it — the safe direction on money leaving us.

    `attempt` counts the earlier attempts of this (payment, amount) that FAILED
    definitively (`refund_intents.failed_at`) or whose refund PROCESSED (`claim_refund`).
    A key stays bound to its attempt: the provider may answer a reused key with the refund
    it already made or failed, so the next attempt needs a new one. An attempt whose
    outcome is unknown is not failed and keeps its key,
    which is the vendor's documented safe retry. Attempt 0 hashes exactly what the key
    always hashed, so keys already sent are unchanged.

    Prefixed `rfnd_` and hex, so it satisfies the vendor's rule — at least 10 characters,
    alphanumerics/hyphens/underscores only (`normal-refunds-idempotent.md`, 9 Oct 2026).
    """
    facts: dict[str, Any] = {"payment_id": payment_id, "amount_inr": str(to_paise(amount_inr))}
    if attempt:
        facts["attempt"] = attempt
    digest = body_hash(facts)
    return f"rfnd_{digest[:32]}"


def razorpay_orders() -> RazorpayOrders:
    """Build the adapter from settings. Call ONLY behind `capability.creates_orders`.

    The asserts are not a second check — they are the statement that the capability
    already made both of them true. A caller that reaches here without asking the seam
    gets an AssertionError in a test rather than an unauthenticated call in production.
    """
    settings = get_settings()
    key_id = settings.razorpay_key_id
    key_secret = razorpay_api_secret()
    assert key_id is not None, "the capability check proved the key id is set"
    assert key_secret is not None, "the capability check proved the API secret is set"
    return RazorpayOrders(key_id=key_id, key_secret=key_secret)


def event_name(envelope: Any) -> str:
    """The top-level `event` string (`webhooks/payments.md`, 9 Oct 2026)."""
    if not isinstance(envelope, dict):
        return ""
    value = envelope.get("event")
    return value if isinstance(value, str) else ""


def extract_captured_payment(envelope: Any, *, tenant_hint: UUID | None = None) -> CapturedPayment:
    """Vendor envelope → `CapturedPayment`, or a refusal that credits nothing.

    The field paths are the documented ones (module docstring). A missing or oddly shaped
    field produces `payment_payload_unrecognized`, never a guess and never a partial
    credit. `tenant_hint` is the tenant OUR order record names, used only when neither the
    payment's nor the order's notes carry one; `payment_objects.verify_order` then checks
    the amount against that record either way.
    """
    entity: Any = None
    if isinstance(envelope, dict):
        payload = envelope.get("payload")
        if isinstance(payload, dict):
            payment = payload.get("payment")
            if isinstance(payment, dict):
                entity = payment.get("entity")
    if not isinstance(entity, dict):
        raise ProblemError.business_rule(
            "payment_payload_unrecognized",
            "This payment event did not match the shape this deployment can read.",
            remediation="Nothing was credited. Check the provider's event format.",
        )

    payment_id = entity.get("id")
    if not isinstance(payment_id, str) or not payment_id.strip():
        raise ProblemError.business_rule(
            "payment_payload_unrecognized",
            "This payment event carried no payment identifier.",
            remediation="Nothing was credited: the identifier is what makes a credit idempotent.",
        )

    currency = entity.get("currency")
    if not isinstance(currency, str) or currency.upper() != SUPPORTED_CURRENCY:
        raise ProblemError.business_rule(
            "payment_currency_unsupported",
            "This account settles in Indian rupees only.",
            remediation="Nothing was credited. A non-INR payment needs a manual adjustment.",
        )

    amount_inr = paise_to_inr(entity.get("amount"))

    # The payment's own notes first (Checkout passes ours), then the order's, which we set
    # server-side and `order.paid` carries beside the payment. `notes` is `[]` when empty.
    notes = entity.get("notes")
    if not note(notes, NOTES_TENANT_KEY):
        order_notes = _order_entity_notes(envelope)
        if order_notes is not None:
            notes = order_notes
    raw_tenant = note(notes, NOTES_TENANT_KEY)
    if raw_tenant is None and tenant_hint is not None:
        raw_tenant = str(tenant_hint)
    try:
        tenant_id = UUID(str(raw_tenant))
    except (TypeError, ValueError) as exc:
        # The tenant is the ONE fact the provider cannot supply on its own — our
        # checkout puts it in `notes`. Without it a payment is real money we cannot
        # attribute, which is an ops problem, not a wallet to guess at.
        raise ProblemError.business_rule(
            "payment_tenant_unresolved",
            "This payment did not say which account it was for.",
            remediation=(
                "Nothing was credited. Record it manually against the right account "
                "once the payer is identified."
            ),
        ) from exc

    # The pack id is OPTIONAL and never fatal: a plain top-up carries none, and a value we
    # cannot read (or one this build no longer offers) simply grants no bonus — it must not
    # refuse a real payment. Only the tenant is load-bearing enough to refuse on.
    raw_pack = note(notes, NOTES_PACK_KEY)
    pack_id = raw_pack.strip() if isinstance(raw_pack, str) and raw_pack.strip() else None

    order_id = entity.get("order_id")
    token_id = entity.get("token_id")
    return CapturedPayment(
        payment_id=payment_id.strip(),
        tenant_id=tenant_id,
        amount_inr=amount_inr,
        currency=SUPPORTED_CURRENCY,
        pack_id=pack_id,
        order_id=order_id.strip() if isinstance(order_id, str) and order_id.strip() else None,
        international=entity.get("international") is True,
        token_id=token_id.strip() if isinstance(token_id, str) and token_id.strip() else None,
    )


def _order_entity_notes(envelope: dict[str, Any]) -> dict[str, Any] | None:
    """`payload.order.entity.notes` on an `order.paid` delivery, or None. Only ever handed
    an envelope `extract_captured_payment` has already read a payment entity out of."""
    payload = envelope.get("payload")
    order = payload.get("order") if isinstance(payload, dict) else None
    entity = order.get("entity") if isinstance(order, dict) else None
    notes = entity.get("notes") if isinstance(entity, dict) else None
    return notes if isinstance(notes, dict) else None


def payment_order_id(envelope: Any) -> str | None:
    """`payload.payment.entity.order_id`, or None. What the receiver resolves a tenant by
    when the notes carry none (`payment_objects.route_for`)."""
    if not isinstance(envelope, dict):
        return None
    payload = envelope.get("payload")
    payment = payload.get("payment") if isinstance(payload, dict) else None
    entity = payment.get("entity") if isinstance(payment, dict) else None
    order_id = entity.get("order_id") if isinstance(entity, dict) else None
    return order_id.strip() if isinstance(order_id, str) and order_id.strip() else None


async def credit_captured_payment(
    session: AsyncSession, *, payment: CapturedPayment, ip: str | None = None
) -> TopUpResult:
    """Put one captured payment on the wallet, exactly once.

    The caller supplies a `tenant_session(payment.tenant_id)` — `credit_ledger`'s RLS
    policy is what isolates this, exactly as on the manual top-up route.

    Order is the whole correctness argument:

    1. `lock_tenant_credits` FIRST, before the lookup. Two deliveries of one payment
       (the provider's retry racing its own first attempt) would otherwise both read
       "not credited" and both append. `find_topup` takes the same lock itself, so the
       ordering holds even for a caller that forgets this line.
    2. the lookup on `ref = payment_id`, which is permanent — unlike an inbox row.
    3. `record_entry`, the only writer, and `write_audit` in the SAME transaction, so
       money that moved without an audit row is not a reachable state.
    """
    await lock_tenant_credits(session, payment.tenant_id)

    existing = await find_topup(session, tenant_id=payment.tenant_id, ref=payment.payment_id)
    if existing is not None:
        entry_id, amount = existing.entry_id, existing.amount_inr
        if amount != payment.amount_inr:
            # One payment id, two amounts. Absorbing this as a replay would swallow the
            # difference silently; refusing is how anyone finds out.
            raise ProblemError.conflict(
                "payment_amount_conflict",
                "That payment is already on this wallet for a different amount.",
                remediation="Nothing was credited a second time. Reconcile against the provider.",
            )
        log.info(
            "razorpay_topup_replay",
            extra={"tenant_id": str(payment.tenant_id), "entry_id": str(entry_id)},
        )
        return TopUpResult(
            entry_id=entry_id,
            balance=await get_balance(session, tenant_id=payment.tenant_id),
            recorded=False,
        )

    # The pack is honoured only when the payment paid its price (`pack_paid_for`), and
    # that one answer drives the paid row's stamp, the lot's rates and the bonus below.
    pack = pack_paid_for(payment.pack_id, payment.amount_inr)
    paid_meta: dict[str, Any] = {"source": PROVIDER, "currency": payment.currency}
    if pack is not None:
        # Stamped on the PAID row too, so the pack a payment bought is recoverable even from
        # the topup entry alone — the ledger stamp survives the catalogue changing later.
        paid_meta["pack_id"] = pack.pack_id
    elif payment.pack_id is not None:
        # Kept under its own key so reconciliation can see what the notes claimed; nothing
        # reads it as the pack bought.
        paid_meta["unhonoured_pack_id"] = payment.pack_id
        log.warning(
            "razorpay_topup_pack_not_paid_for",
            extra={"tenant_id": str(payment.tenant_id), "payment_ref": payment.payment_id},
        )
    balance = await record_entry(
        session,
        tenant_id=payment.tenant_id,
        delta=payment.amount_inr,
        reason="topup",
        ref=payment.payment_id,
        meta=paid_meta,
    )
    written = await find_topup(session, tenant_id=payment.tenant_id, ref=payment.payment_id)
    assert written is not None, "the row was inserted in this transaction"

    # THE LOT THIS PURCHASE OPENS (D-547), in the SAME transaction as the row that paid
    # for it. The rates are the PACK's when a pack was chosen and the free-amount rule's
    # when one was not (plan §0 Q3) — resolved once, here, because this is the only place
    # that knows both the pack id and the rupees that actually arrived. Anything already
    # owed is repaid before the lot opens (Q5), so a client who overdrew does not get
    # calling time they have not paid for.
    credited = await apply_credit_to_lots(
        session,
        tenant_id=payment.tenant_id,
        credits_inr=payment.amount_inr,
        balance_after=balance.amount_inr,
        rates=(await rate_card_at(session, at=datetime.now(UTC))).for_purchase(
            pack_id=None if pack is None else pack.pack_id, amount_inr=payment.amount_inr
        ),
        source="topup",
        pack_id=None if pack is None else pack.pack_id,
        ledger_entry_id=written.entry_id,
    )

    await write_audit(
        session,
        action="credit.topup",
        # No human took this action, and naming one would be a lie in the one log that
        # is supposed to be evidence. The provider callback is a system actor.
        actor_type="system",
        tenant_id=payment.tenant_id,
        object_type="credit_ledger",
        object_id=str(written.entry_id),
        ip=ip,
        summary={
            "source": PROVIDER,
            "payment_ref": payment.payment_id,
            "amount_inr": str(payment.amount_inr),
            "balance_after_inr": str(balance.amount_inr),
            # WHICH LOT THIS PAYMENT OPENED and what it had to repay first — the two
            # facts a later "why is my runway shorter than I paid for" question asks,
            # and neither is derivable from the ledger row alone.
            "lot_id": str(credited.lot_id) if credited.lot_id is not None else None,
            "repaid_overdraft_inr": str(credited.repaid_overdraft_inr),
        },
    )
    log.info(
        "razorpay_topup_recorded",
        extra={"tenant_id": str(payment.tenant_id), "entry_id": str(written.entry_id)},
    )
    # THE ONE PAYMENT-CREDITED HOOK (D-697): the first payment ends a trial and refreshes the
    # account's agents, in this transaction.
    await on_payment_credited(
        session, tenant_id=payment.tenant_id, amount_inr=payment.amount_inr, via="wallet_topup"
    )

    # The volume bonus, in the SAME transaction as the paid credit, so a wallet can never
    # hold the paid credits of a pack without its bonus (or vice versa). Idempotent on the
    # payment id under `reason='bonus'` (`ux_credit_ledger_bonus_ref`); a payment carrying no
    # pack, a pack this build no longer offers, or a pack whose price it did not pay grants
    # nothing and leaves `balance` as the paid-only figure above.
    if pack is None:
        return TopUpResult(entry_id=written.entry_id, balance=balance, recorded=True)
    return await _grant_pack_bonus(
        session, payment=payment, pack=pack, paid_entry_id=written.entry_id, ip=ip
    )


async def _grant_pack_bonus(
    session: AsyncSession,
    *,
    payment: CapturedPayment,
    pack: CreditPack,
    paid_entry_id: UUID,
    ip: str | None,
) -> TopUpResult:
    """Append the pack's bonus credits as one `bonus` ledger entry, exactly once.

    Keyed on the payment id under `reason='bonus'`, a namespace distinct from the paid
    `topup` row (which is keyed on the same id under `reason='topup'`), so the two never
    collide and each is independently idempotent. The `find_entry_by_ref` guard makes a
    re-run a no-op rather than an IntegrityError against the unique index — the same
    check-then-write-under-lock discipline `credit_captured_payment` uses for the paid leg.

    A zero bonus (the 0%-bonus starter pack) writes nothing: `record_entry` returns early on
    a zero delta anyway, and a ₹0 ledger row is noise, so the paid-only balance is returned.
    """
    bonus_inr = pack.bonus_credits
    if bonus_inr <= 0:
        return TopUpResult(
            entry_id=paid_entry_id,
            balance=await get_balance(session, tenant_id=payment.tenant_id),
            recorded=True,
        )

    existing_bonus = await find_entry_by_ref(
        session, tenant_id=payment.tenant_id, reason="bonus", ref=payment.payment_id
    )
    if existing_bonus is not None:
        log.info(
            "razorpay_pack_bonus_replay",
            extra={"tenant_id": str(payment.tenant_id), "entry_id": str(existing_bonus.entry_id)},
        )
        return TopUpResult(
            entry_id=paid_entry_id,
            balance=await get_balance(session, tenant_id=payment.tenant_id),
            recorded=True,
            bonus_entry_id=existing_bonus.entry_id,
            bonus_inr=existing_bonus.amount_inr,
        )

    balance = await record_entry(
        session,
        tenant_id=payment.tenant_id,
        delta=bonus_inr,
        reason="bonus",
        ref=payment.payment_id,
        meta={
            "kind": PACK_BONUS_META_KIND,
            "source": PROVIDER,
            "pack_id": pack.pack_id,
            # The paid row this bonus was earned on, so an auditor can pair the two without
            # string surgery. A digit STRING (hard rule 7): a bonus that goes into JSON as a
            # number comes back a float in some reader.
            "paid_entry_id": str(paid_entry_id),
            "amount_inr": str(bonus_inr),
        },
    )
    written_bonus = await find_entry_by_ref(
        session, tenant_id=payment.tenant_id, reason="bonus", ref=payment.payment_id
    )
    assert written_bonus is not None, "the bonus row was inserted in this transaction"

    # A LEGACY BONUS IS CREDIT, SO IT OPENS A LOT LIKE ANY OTHER (plan §2.3 invariant 1:
    # `SUM(credits_remaining)` equals the balance). At the LIST rates and not the pack's,
    # for plan §0 Q4's reason — a gift is spent at the standard price — and under
    # `source='bonus_legacy'`, which is the value that exists so this credit is
    # recognisable for what it was after the reason itself is removed (plan §10).
    await apply_credit_to_lots(
        session,
        tenant_id=payment.tenant_id,
        credits_inr=bonus_inr,
        balance_after=balance.amount_inr,
        rates=(await rate_card_at(session, at=datetime.now(UTC))).list_rates(),
        source="bonus_legacy",
        pack_id=pack.pack_id,
        ledger_entry_id=written_bonus.entry_id,
    )

    await write_audit(
        session,
        action="credit.pack_bonus",
        actor_type="system",
        tenant_id=payment.tenant_id,
        object_type="credit_ledger",
        object_id=str(written_bonus.entry_id),
        ip=ip,
        summary={
            "source": PROVIDER,
            "pack_id": pack.pack_id,
            "payment_ref": payment.payment_id,
            "paid_entry_id": str(paid_entry_id),
            "bonus_inr": str(bonus_inr),
            "balance_after_inr": str(balance.amount_inr),
        },
    )
    log.info(
        "razorpay_pack_bonus_recorded",
        extra={
            "tenant_id": str(payment.tenant_id),
            "entry_id": str(written_bonus.entry_id),
            "pack_id": pack.pack_id,
        },
    )
    return TopUpResult(
        entry_id=paid_entry_id,
        balance=balance,
        recorded=True,
        bonus_entry_id=written_bonus.entry_id,
        bonus_inr=bonus_inr,
    )


@dataclass(frozen=True, slots=True)
class RefundEvent:
    """OUR normalized refund. Nothing downstream of `extract_refund` sees a vendor payload
    — the same discipline `CapturedPayment` imposes."""

    refund_id: str
    payment_id: str
    tenant_id: UUID
    amount_inr: Decimal
    currency: str


def extract_refund(envelope: Any, *, tenant_hint: UUID | None = None) -> RefundEvent:
    """A `refund.processed` envelope → `RefundEvent`, or a refusal that moves nothing.

    Every field path is documented (`webhooks/refunds.md`, 9 Oct 2026): `payload.refund.entity.
    {id, payment_id, amount, currency, notes, status}` with `amount` an integer count of
    paise. Read in this one function so verifying it against a real account is a single
    change and so being wrong is loud: a shape it cannot read is `refund_payload_unrecognized`
    and the receiver answers 422 without touching the ledger.

    The tenant is resolved from `notes.whyb_tenant_id`, which `create_refund` puts on
    every refund WE issue. A refund created from the Razorpay dashboard carries no such
    notes; for it the caller passes `tenant_hint`, the tenant of the refunded PAYMENT, read
    from our order record or the payment's own notes (`payload.payment.entity` rides beside
    the refund, `webhooks/refunds.md`, read 18 Dec 2026). With neither, the refund resolves
    to `payment_tenant_unresolved`. Our refund notes win over the hint.
    """
    entity: Any = None
    if isinstance(envelope, dict):
        payload = envelope.get("payload")
        if isinstance(payload, dict):
            refund = payload.get("refund")
            if isinstance(refund, dict):
                entity = refund.get("entity")
    if not isinstance(entity, dict):
        raise ProblemError.business_rule(
            "refund_payload_unrecognized",
            "This refund event did not match the shape this deployment can read.",
            remediation="Nothing was recorded. Check the provider's event format.",
        )

    refund_id = entity.get("id")
    if not isinstance(refund_id, str) or not refund_id.strip():
        raise ProblemError.business_rule(
            "refund_payload_unrecognized",
            "This refund event carried no refund identifier.",
            remediation="Nothing was recorded: the identifier is what makes the entry idempotent.",
        )

    payment_id = entity.get("payment_id")
    if not isinstance(payment_id, str) or not payment_id.strip():
        raise ProblemError.business_rule(
            "refund_payload_unrecognized",
            "This refund event did not name the payment it reverses.",
            remediation="Nothing was recorded. Reconcile against the provider.",
        )

    currency = entity.get("currency")
    if not isinstance(currency, str) or currency.upper() != SUPPORTED_CURRENCY:
        raise ProblemError.business_rule(
            "payment_currency_unsupported",
            "This account settles in Indian rupees only.",
            remediation="Nothing was recorded. A non-INR refund needs a manual adjustment.",
        )

    amount_inr = paise_to_inr(entity.get("amount"))

    raw_tenant = note(entity.get("notes"), NOTES_TENANT_KEY)
    if raw_tenant is None and tenant_hint is not None:
        raw_tenant = str(tenant_hint)
    try:
        tenant_id = UUID(str(raw_tenant))
    except (TypeError, ValueError) as exc:
        raise ProblemError.business_rule(
            "payment_tenant_unresolved",
            "This refund did not say which account it was for.",
            remediation=(
                "Nothing was recorded. Record it manually against the right account "
                "once the payment is identified."
            ),
        ) from exc

    return RefundEvent(
        refund_id=refund_id.strip(),
        payment_id=payment_id.strip(),
        tenant_id=tenant_id,
        amount_inr=amount_inr,
        currency=SUPPORTED_CURRENCY,
    )


#: WHAT A REFUND ROW SAYS IT REVERSES. `credit_refund` stamps `meta.payment_ref` on every
#: entry it writes, so "how much of this payment has gone back" is one indexed-by-tenant scan
#: of the wallet rather than a join against the provider. Named because two readers ask it —
#: the aggregate ceiling on the refund route and the bonus clawback below — and a second
#: spelling of one money predicate is the shape this module has already been bitten by.
_REFUNDED_FOR_PAYMENT_SQL: Final = (
    "SELECT COALESCE(SUM(abs(delta)), 0) FROM credit_ledger "
    "WHERE tenant_id = :tid AND reason = 'refund' AND meta->>'payment_ref' = :pid"
)


async def refunded_total_inr(session: AsyncSession, *, tenant_id: UUID, payment_id: str) -> Decimal:
    """How much of this payment is already back with the client, across every refund of it.

    **THE PER-REQUEST CEILING WAS NOT A CEILING.** `issue_tenant_refund` refused an amount
    larger than the payment and nothing else, so ₹2,000 and then ₹1,000 against a ₹2,500
    top-up both passed — two provider refunds, two compensating entries, ₹500 returned that
    the client never paid. A ceiling that only ever sees one request cannot bound a total,
    and on an append-only ledger the second entry cannot afterwards be taken back.

    Read under `lock_tenant_credits` when a write depends on it: this is the check half of a
    check-then-write, and the lock is what stops two operators refunding the same remainder.
    """
    total = (
        await session.execute(
            text(_REFUNDED_FOR_PAYMENT_SQL), {"tid": tenant_id, "pid": payment_id}
        )
    ).scalar()
    return Decimal(str(total or 0))


@dataclass(frozen=True, slots=True)
class RefundClaim:
    """The outcome of claiming a refund BEFORE the provider is asked for it."""

    #: The key sent to the provider, and the unique key of the claim row.
    refund_key: str
    #: False when this exact refund was already claimed — a replay, not a second refund.
    #: The caller still calls the provider (its own idempotency collapses the two) but
    #: must not release the claim on failure: it is not this request's to withdraw.
    claimed: bool


async def claimed_refund_total_inr(
    session: AsyncSession, *, tenant_id: UUID, payment_id: str
) -> Decimal:
    """How much of this payment refunds have already been COMMITTED TO — claimed, not
    settled.

    The ceiling's own read. It counts claims rather than `credit_ledger` rows because a
    refund the provider has accepted and not yet processed has moved real money and has no
    ledger entry yet (`credit_refund` is keyed on the provider's refund id, which is its
    answer to the call). Measuring the ceiling against settlements is what let two
    concurrent refunds of one payment both pass it.

    Read under `lock_tenant_credits` when a write depends on it: it is the check half of a
    check-then-write whose write is an irreversible provider call.
    """
    total = (
        await session.execute(
            text(
                "SELECT COALESCE(SUM(amount_inr), 0) FROM refund_intents "
                "WHERE tenant_id = :tid AND payment_ref = :pid AND failed_at IS NULL"
            ),
            {"tid": tenant_id, "pid": payment_id},
        )
    ).scalar()
    return Decimal(str(total or 0))


#: The in-flight claim of one (payment, amount) a repeat request replays: not failed, and
#: its refund not on the ledger (`credit_refund` binds and records it as one act).
_LIVE_CLAIM_SQL: Final = (
    "SELECT ri.refund_key FROM refund_intents ri WHERE ri.tenant_id = :tid "
    "AND ri.payment_ref = :pid AND ri.amount_inr = :amount AND ri.failed_at IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM credit_ledger cl WHERE cl.tenant_id = :tid "
    "AND cl.reason = 'refund' AND cl.ref = ri.refund_ref) "
    "ORDER BY ri.created_at DESC, ri.id DESC LIMIT 1"
)

#: Live claims of this payment whose refund is not on the ledger yet and whose credit is
#: not held. A claim is settled by the ledger row its bound `refund_ref` names
#: (`credit_refund` binds an unbound one); a held claim's credit is already off the lot.
_PENDING_CLAIMS_SQL: Final = (
    "SELECT COALESCE(SUM(ri.amount_inr), 0) FROM refund_intents ri "
    "WHERE ri.tenant_id = :tid AND ri.payment_ref = :pid AND ri.failed_at IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM credit_ledger cl WHERE cl.tenant_id = :tid "
    "AND cl.reason = 'refund' AND cl.ref = ri.refund_ref) "
    "AND NOT EXISTS (SELECT 1 FROM credit_ledger h WHERE h.tenant_id = :tid "
    f"AND h.reason = 'adjustment' AND h.ref = '{CLAIM_HOLD_REF_PREFIX}' || ri.refund_key)"
)

#: Processed refunds of this payment that no claim made: one issued from the provider's
#: dashboard and recorded by reconciliation. They count against the payment like a claim.
_UNCLAIMED_REFUNDS_SQL: Final = (
    "SELECT COALESCE(SUM(abs(cl.delta)), 0) FROM credit_ledger cl "
    "WHERE cl.tenant_id = :tid AND cl.reason = 'refund' AND cl.meta->>'payment_ref' = :pid "
    "AND NOT EXISTS (SELECT 1 FROM refund_intents ri WHERE ri.tenant_id = :tid "
    "AND ri.refund_ref = cl.ref)"
)


@dataclass(frozen=True, slots=True)
class RefundInFlight:
    """A refund whose money has not reached the ledger yet."""

    amount_inr: Decimal
    requested_at: datetime
    #: Whether its credit is held off the balance (`refund_hold`). False only for a claim
    #: made before refunds were held.
    set_aside: bool


async def refunds_in_flight(
    session: AsyncSession, *, tenant_id: UUID, limit: int
) -> list[RefundInFlight]:
    """The tenant's refunds not yet processed, newest first: the client's "refund on its
    way" rows. Live claims, and refunds made on the provider's dashboard whose credit is
    held. A processed refund is a ledger row and a failed one is `failed_at` or a released
    hold, so neither appears here."""
    rows = (
        await session.execute(
            text(
                "SELECT ri.amount_inr, ri.created_at, EXISTS (SELECT 1 FROM credit_ledger h "
                "WHERE h.tenant_id = :tid AND h.reason = 'adjustment' "
                "AND h.ref = :claim_prefix || ri.refund_key) "
                "FROM refund_intents ri "
                "WHERE ri.tenant_id = :tid AND ri.failed_at IS NULL "
                "AND NOT EXISTS (SELECT 1 FROM credit_ledger cl WHERE cl.tenant_id = :tid "
                "AND cl.reason = 'refund' AND cl.ref = ri.refund_ref) "
                f"UNION ALL SELECT o.amount, o.occurred_at, TRUE FROM ({OPEN_HOLDS_SQL}) o "
                "WHERE o.hold_key LIKE :dashboard_prefix "
                "ORDER BY 2 DESC LIMIT :limit"
            ),
            {
                "tid": tenant_id,
                "limit": limit,
                "claim_prefix": CLAIM_HOLD_REF_PREFIX,
                "dashboard_prefix": dashboard_hold_key("") + "%",
            },
        )
    ).all()
    return [
        RefundInFlight(amount_inr=Decimal(str(r[0])), requested_at=r[1], set_aside=bool(r[2]))
        for r in rows
    ]


async def _scalar_inr(
    session: AsyncSession, sql: str, *, tenant_id: UUID, payment_id: str
) -> Decimal:
    total = (await session.execute(text(sql), {"tid": tenant_id, "pid": payment_id})).scalar()
    return Decimal(str(total or 0))


async def committed_refund_total_inr(
    session: AsyncSession, *, tenant_id: UUID, payment_id: str
) -> Decimal:
    """Everything of this payment already going back: live claims, plus processed refunds
    no claim made. `claimed_refund_total_inr` alone misses a dashboard refund, so the
    payment ceiling would let the same rupees be refunded twice."""
    claimed = await claimed_refund_total_inr(session, tenant_id=tenant_id, payment_id=payment_id)
    unclaimed = await _scalar_inr(
        session, _UNCLAIMED_REFUNDS_SQL, tenant_id=tenant_id, payment_id=payment_id
    )
    return claimed + unclaimed


async def _bind_claim_to_landed_refund(session: AsyncSession, *, refund: RefundEvent) -> None:
    """Bind the live, unbound claim this refund settles, when the console never heard the
    provider's answer and the refund reached us by webhook or reconciliation. Without it the
    claim reads as pending for ever and holds back credit that is refundable."""
    await session.execute(
        text(
            "UPDATE refund_intents SET refund_ref = :rid WHERE id = ("
            "SELECT id FROM refund_intents WHERE tenant_id = :tid AND payment_ref = :pid "
            "AND amount_inr = :amount AND refund_ref IS NULL AND failed_at IS NULL "
            "ORDER BY created_at, id LIMIT 1) "
            "AND NOT EXISTS (SELECT 1 FROM refund_intents WHERE tenant_id = :tid "
            "AND refund_ref = :rid)"
        ),
        {
            "tid": refund.tenant_id,
            "pid": refund.payment_id,
            "amount": refund.amount_inr,
            "rid": refund.refund_id,
        },
    )


async def unspent_credit_of_payment(
    session: AsyncSession, *, tenant_id: UUID, payment_id: str, entry_id: UUID
) -> Decimal:
    """What of this payment's purchased credit the client has not spent, has not lapsed and
    is not already being refunded: its lot's remaining credit, less claims whose refund is
    not on the ledger yet (a processed refund has already taken its credit off the lot).

    Pending is counted per claim, not as claims minus refunds: a dashboard refund has no
    claim, and subtracting it would cancel a claim still in flight.

    Lapsed credit is not refundable (D-980). The daily sweep zeroes a lapsed lot, but a lot
    past its `expires_at` that the sweep has not reached yet still holds its credit, so the
    date is read here too rather than trusting the sweep to have run. A lot with no
    `expires_at` (bought before the expiry terms, D-900, or a grant) never lapses."""
    lot = await purchase_lot_of_entry(session, tenant_id=tenant_id, ledger_entry_id=entry_id)
    if lot is None:
        return Decimal("0.00")
    remaining = (
        await session.execute(
            text(
                "SELECT CASE WHEN expires_at IS NOT NULL AND expires_at <= now() THEN 0 "
                "ELSE credits_remaining END FROM credit_lots WHERE id = :lid"
            ),
            {"lid": lot.lot_id},
        )
    ).scalar()
    pending = await _scalar_inr(
        session, _PENDING_CLAIMS_SQL, tenant_id=tenant_id, payment_id=payment_id
    )
    return to_paise(max(Decimal(str(remaining or 0)) - pending, Decimal("0")))


async def refundable_of_payment(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    payment_id: str,
    payment_total_inr: Decimal,
    topup_entry_id: UUID,
) -> Decimal:
    """The most a new refund of this payment may be: the lesser of what the payment has not
    already had refunded and its unspent, unlapsed credit. The figure `claim_refund`'s two
    ceilings enforce, and the one the admin refund screen shows."""
    claimed = await committed_refund_total_inr(session, tenant_id=tenant_id, payment_id=payment_id)
    unspent = await unspent_credit_of_payment(
        session, tenant_id=tenant_id, payment_id=payment_id, entry_id=topup_entry_id
    )
    return to_paise(max(min(payment_total_inr - claimed, unspent), Decimal("0")))


async def claim_refund(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    payment_id: str,
    amount_inr: Decimal,
    payment_total_inr: Decimal,
    topup_entry_id: UUID,
) -> RefundClaim:
    """Reserve one refund against a payment, or refuse it. **Commit before calling the
    provider.**

    THE DEFECT THIS CLOSES, stated where the fix is rather than only in the migration.
    The ceiling on "the refunds of one payment may not exceed the payment" was checked
    against `credit_ledger` inside a `tenant_session` and the provider was called AFTER
    that block ended — and `pg_advisory_xact_lock` is released by COMMIT. So the lock was
    gone before the act it was guarding: ₹2,000 and ₹1,000 against a ₹2,500 top-up, asked
    for at the same moment, both read "nothing refunded yet" and both issued a provider
    refund. ₹500 returned that the client never paid, as two compensating entries an
    append-only ledger cannot take back (hard rule 4).

    A claim COMMITTED before the network call is what makes the section span it. The lock
    still serializes the read-decide-write, and `ux_refund_intents_tenant_key` is the
    backstop behind it exactly as `ux_usage_events_tenant_call_unit` is behind
    `lock_call_writes`.

    **A REPEAT OF AN AMOUNT STILL IN FLIGHT IS A REPLAY AND IS ALLOWED THROUGH.** While a
    claim of the same `(payment_id, amount)` is live and its refund has not processed, a
    second click is the same key at the vendor and the same row here — it can only collapse
    onto the refund that already exists, never add to what was returned, so it must not be
    refused as a breach of a ceiling it does not move.

    **ONCE THAT REFUND HAS PROCESSED, THE SAME AMOUNT AGAIN IS A NEW REFUND** (D-1014):
    it gets a new key and passes the dispute check and both ceilings like any
    other. Treating it as a replay sent the provider the processed refund's key, which can
    only collapse onto that refund, and skipped the dispute check and the ceilings.

    A NEW claim is refused while a dispute on the payment is open (`refund_payment_disputed`)
    or after one was lost (`refund_payment_charged_back`): a refund beside a chargeback can
    return the same money twice, so the dispute is accepted or contested instead (Stripe's
    guidance for a disputed charge, docs.stripe.com/refunds `charge_for_pending_refund_
    disputed`, read 26 Oct 2026). A won dispute puts the payment back to normal.

    Raises `refund_exceeds_payment` when a NEW claim would take the total past the
    payment, and `refund_exceeds_unspent` when it is more than the payment's unspent credit.
    Nothing is written on any refusal and nothing has been asked of the provider.
    """
    await lock_tenant_credits(session, tenant_id)
    live = (
        await session.execute(
            text(_LIVE_CLAIM_SQL), {"tid": tenant_id, "pid": payment_id, "amount": amount_inr}
        )
    ).scalar()
    if live is not None:
        return RefundClaim(refund_key=str(live), claimed=False)
    await _refuse_if_disputed(session, tenant_id=tenant_id, payment_id=payment_id)
    # Every earlier attempt of this (payment, amount) is now failed or processed (a live one
    # returned above), and each needs a key of its own: a reused key would collapse onto the
    # refund that failed or the refund that already went back.
    earlier_attempts = (
        await session.execute(
            text(
                "SELECT count(*) FROM refund_intents WHERE tenant_id = :tid "
                "AND payment_ref = :pid AND amount_inr = :amount"
            ),
            {"tid": tenant_id, "pid": payment_id, "amount": amount_inr},
        )
    ).scalar()
    key = refund_idempotency_key(
        payment_id=payment_id, amount_inr=amount_inr, attempt=int(earlier_attempts or 0)
    )

    claimed = await committed_refund_total_inr(session, tenant_id=tenant_id, payment_id=payment_id)
    remaining = payment_total_inr - claimed
    if amount_inr > remaining:
        raise ProblemError.business_rule(
            "refund_exceeds_payment",
            f"That payment was ₹{to_paise(payment_total_inr)}, ₹{to_paise(claimed)} of it "
            f"has already been refunded, and this asks to refund ₹{to_paise(amount_inr)}.",
            remediation=(
                f"Refund at most the ₹{to_paise(max(remaining, Decimal('0')))} still "
                "outstanding on it."
            ),
        )
    # Used credit (D-699) and lapsed credit (D-980) are not refundable. Checked here, under
    # the lock and against the committed claims, for the payment ceiling's reason: read
    # before the claim, two refunds that each fit the unspent credit both pass and together
    # return credit already spent.
    unspent = await unspent_credit_of_payment(
        session, tenant_id=tenant_id, payment_id=payment_id, entry_id=topup_entry_id
    )
    if amount_inr > unspent:
        most = to_paise(max(min(remaining, unspent), Decimal("0")))
        raise ProblemError.business_rule(
            "refund_exceeds_unspent",
            f"Only ₹{most} of this payment can be refunded. Credit that was used or has "
            "lapsed is not refundable.",
            remediation=(
                f"Refund at most ₹{most}."
                if most > 0
                else "Nothing on this payment can be refunded."
            ),
        )
    await session.execute(
        text(
            "INSERT INTO refund_intents (id, tenant_id, payment_ref, refund_key, amount_inr, "
            "created_at) VALUES (:id, :tid, :pid, :key, :amount, now())"
        ),
        {
            "id": uuid7(),
            "tid": tenant_id,
            "pid": payment_id,
            "key": key,
            "amount": amount_inr,
        },
    )
    # The credit leaves the client's balance now, under the lock the ceilings were checked
    # under, rather than when the refund processes days later: in between it could be
    # spent on calls and then refunded as well (`refund_hold`).
    await hold_refund(
        session,
        tenant_id=tenant_id,
        key=claim_hold_key(key),
        amount_inr=amount_inr,
        payment_id=payment_id,
        paid_entry_id=topup_entry_id,
        source=PROVIDER,
    )
    log.info(
        "razorpay_refund_claimed",
        extra={"tenant_id": str(tenant_id), "payment_ref": payment_id},
    )
    return RefundClaim(refund_key=key, claimed=True)


async def release_refund_claim(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    refund_key: str,
    refund_id: str | None = None,
    only_unbound: bool = False,
) -> None:
    """Fail a claim whose refund definitively did not happen.

    `refund_id` is the provider refund that failed, when one is known. It is bound to a
    claim that had none, so a replay of that failure finds it here
    (`claim_of_failed_refund`) instead of falling through to a later unbound claim.

    A refund the provider REFUSED (or never received, or reported failed) moved no money,
    so the claim must not go on counting against the client's remaining refundable balance.
    It is marked `failed_at` rather than deleted, so the next attempt of the same amount
    counts it and derives a new idempotency key (`refund_idempotency_key`'s `attempt`).

    `only_unbound` leaves a claim the provider already answered with a refund id alone: a
    refusal of a later request under the same key cannot un-make that refund.

    The credit the claim set aside goes back to the client in the same transaction.
    """
    await lock_tenant_credits(session, tenant_id)
    failed = (
        await session.execute(
            text(
                "UPDATE refund_intents SET failed_at = now(), "
                "refund_ref = COALESCE(refund_ref, CAST(:rid AS text)) "
                "WHERE tenant_id = :tid AND refund_key = :key AND failed_at IS NULL "
                "AND (NOT :only_unbound OR refund_ref IS NULL) RETURNING payment_ref"
            ),
            {"tid": tenant_id, "key": refund_key, "rid": refund_id, "only_unbound": only_unbound},
        )
    ).scalar()
    if failed is not None:
        await release_refund_hold(
            session,
            tenant_id=tenant_id,
            key=claim_hold_key(refund_key),
            payment_id=str(failed),
            source=PROVIDER,
        )
    log.info(
        "razorpay_refund_claim_released",
        extra={"tenant_id": str(tenant_id)},
    )


async def bind_refund_claim(
    session: AsyncSession, *, tenant_id: UUID, refund_key: str, refund_id: str
) -> None:
    """Record the provider refund a claim became, so `refund.failed` can name it."""
    await session.execute(
        text(
            "UPDATE refund_intents SET refund_ref = :rid "
            "WHERE tenant_id = :tid AND refund_key = :key AND refund_ref IS NULL"
        ),
        {"tid": tenant_id, "key": refund_key, "rid": refund_id},
    )


async def claim_of_failed_refund(
    session: AsyncSession, *, tenant_id: UUID, refund: RefundEvent, issued_by_us: bool
) -> str | None:
    """The live claim a `refund.failed` event fails: the one bound to that refund id, or,
    for an attempt whose answer never reached us, the unbound live claim of that payment
    and amount. None when no live claim matches: a late event for an attempt already
    failed, or a refund made outside this platform.

    `issued_by_us` is whether the refund carries the notes `issue_refund` puts on every
    refund we create. Only such a refund may fall back to an unbound claim: a failed refund
    made from the provider's dashboard on the same payment and amount is not the console's
    attempt, whose answer was lost and which may have moved money.

    A failure already recorded against this refund id is a replay (a redelivered webhook,
    or the same failed refund in the next reconciliation listing), and answers None: the
    unbound claim it would otherwise find belongs to a later attempt of the same amount,
    which may have moved money. So does a refund already on the ledger: processed is a
    refund's final state (razorpay.com/docs/payments/refunds, read 18 Dec 2026), so a
    failure arriving after it is a stale delivery and must not give its credit back."""
    row = (
        await session.execute(
            text(
                "SELECT refund_key FROM refund_intents WHERE tenant_id = :tid "
                "AND failed_at IS NULL AND (refund_ref = :rid OR (:ours AND refund_ref IS NULL "
                "AND payment_ref = :pid AND amount_inr = :amount)) "
                "AND NOT EXISTS (SELECT 1 FROM refund_intents f WHERE f.tenant_id = :tid "
                "AND f.refund_ref = :rid AND f.failed_at IS NOT NULL) "
                "AND NOT EXISTS (SELECT 1 FROM credit_ledger cl WHERE cl.tenant_id = :tid "
                "AND cl.reason = 'refund' AND cl.ref = :rid) "
                "ORDER BY (refund_ref = :rid) DESC NULLS LAST LIMIT 1"
            ),
            {
                "tid": tenant_id,
                "rid": refund.refund_id,
                "pid": refund.payment_id,
                "amount": refund.amount_inr,
                "ours": issued_by_us,
            },
        )
    ).scalar()
    return None if row is None else str(row)


async def _refuse_if_disputed(session: AsyncSession, *, tenant_id: UUID, payment_id: str) -> None:
    """Refuse a new refund of a payment its customer's bank is disputing or has charged back."""
    status = (
        await session.execute(
            text(
                "SELECT status FROM payment_disputes WHERE tenant_id = :tid "
                "AND payment_id = :pid AND status = ANY(:blocking) "
                "ORDER BY (status = 'lost') DESC LIMIT 1"
            ),
            {"tid": tenant_id, "pid": payment_id, "blocking": [*OPEN_STATES, "lost"]},
        )
    ).scalar()
    if status is None:
        return
    if status == "lost":
        raise ProblemError.business_rule(
            "refund_payment_charged_back",
            "This payment was charged back: the customer's bank has already returned it.",
            remediation="Do not refund it again. Check the dispute on the disputes page.",
        )
    raise ProblemError.business_rule(
        "refund_payment_disputed",
        "The customer's bank is disputing this payment, so it cannot be refunded now.",
        remediation=(
            "Answer the dispute instead: accept it to return the money, or contest it. If "
            "the dispute is won, the payment can be refunded as usual."
        ),
    )


async def _clawed_back_bonus_inr(
    session: AsyncSession, *, tenant_id: UUID, payment_id: str
) -> Decimal:
    """How much of this pack's bonus previous refunds have already taken back.

    Keyed on `meta.kind` AND `meta.payment_ref`, so it counts the clawbacks of THIS purchase
    and nothing else — the grant itself is a positive `bonus` row with a different kind, and
    a filter on the sign alone would have counted it.
    """
    total = (
        await session.execute(
            text(
                "SELECT COALESCE(SUM(abs(delta)), 0) FROM credit_ledger "
                "WHERE tenant_id = :tid AND reason = 'bonus' AND meta->>'kind' = :kind "
                "AND meta->>'payment_ref' = :pid"
            ),
            {"tid": tenant_id, "kind": PACK_BONUS_CLAWBACK_META_KIND, "pid": payment_id},
        )
    ).scalar()
    return Decimal(str(total or 0))


async def _claw_back_pack_bonus(
    session: AsyncSession, *, refund: RefundEvent, ip: str | None
) -> Decimal:
    """Take back the share of a pack's BONUS that this refund reverses. Returns what moved.

    **THE DEFECT.** A pack grants paid credits and, on top, bonus credits WE fund
    (`_grant_pack_bonus`). A refund reversed the paid leg only, so a client could buy the
    ₹2,999 pack, receive ₹3,088.97 of credits, ask for their money back and keep ₹89.97 of
    talk time — repeatably, for as long as they cared to. Nothing in the wallet, the
    reconciler or the invoice would have shown it as anything but a bonus somebody earned.

    **PROPORTIONAL, AND EXPRESSED AS A CUMULATIVE TARGET RATHER THAN AN INCREMENT.** The
    bonus is consideration for the purchase, so half the purchase back is half the bonus
    back. Computing "bonus x (total refunded so far) / (amount paid)" and subtracting what
    previous refunds already clawed makes the SEQUENCE of partial refunds land on exactly
    the bonus granted — an increment quantized per refund would not, and the residue would
    be a few paise of free credit or a few paise of overdraft that nothing could explain.
    Clamped at the bonus so no arithmetic can take back more than was ever given.

    Written as a `bonus` entry keyed on the REFUND id, a key distinct from the grant's
    (which is keyed on the payment id) and unique under `ux_credit_ledger_bonus_ref`, so the
    reversal is idempotent in the database exactly as every other writer on this ledger is.

    `allow_negative=True` for `credit_refund`'s reason: the credits may already be spent,
    and refusing to record a movement that happened would hide it.
    """
    paid = await find_topup(session, tenant_id=refund.tenant_id, ref=refund.payment_id)
    grant = await find_entry_by_ref(
        session, tenant_id=refund.tenant_id, reason="bonus", ref=refund.payment_id
    )
    # No paid row (a refund of a payment this wallet never recorded) or no bonus (a plain
    # top-up, or the 0%-bonus starter pack): there is nothing proportional to take back.
    if paid is None or paid.amount_inr <= 0 or grant is None or grant.amount_inr <= 0:
        return Decimal("0")

    refunded = await refunded_total_inr(
        session, tenant_id=refund.tenant_id, payment_id=refund.payment_id
    )
    # The ledger's one rounding rule (`rates.ROUNDING`, half-up to `MONEY_Q`), applied to the
    # CUMULATIVE target so each refund's rounding is re-absorbed by the next and the last lands
    # on the grant exactly; the clamp keeps a half-up from ever taking more than was granted.
    target = min(
        grant.amount_inr,
        (grant.amount_inr * refunded / paid.amount_inr).quantize(MONEY_Q, rounding=ROUNDING),
    )
    already = await _clawed_back_bonus_inr(
        session, tenant_id=refund.tenant_id, payment_id=refund.payment_id
    )
    delta = target - already
    if delta <= 0:
        return Decimal("0")

    # THE BONUS'S OWN LOT, taken back in the same transaction and BEFORE the ledger row,
    # because the row carries the answer in `meta.lots` — `credit_routes`' adjustment
    # ordering, for the same reason (D-561). `_grant_pack_bonus` opened a `bonus_legacy`
    # lot named by `grant.entry_id`; without this the clawback debited the wallet and left
    # that lot standing, and the runway kept quoting minutes the bonus no longer funded.
    #
    # ⚠ UNREACHABLE TODAY, AND FIXED ANYWAY: every pack in `credit_packs.PACK_CATALOGUE`
    # carries `bonus_pct = 0` (D-547 made the bigger pack a CHEAPER MINUTE rather than
    # bonus credits), so `_grant_pack_bonus` writes nothing and the early return above
    # fires on `grant is None` for every purchase this build can make. The day a non-zero
    # bonus returns, the defect returns with it — and it would return silently.
    removal = await remove_credit_from_lots(
        session,
        tenant_id=refund.tenant_id,
        corrected_entry_id=grant.entry_id,
        amount_inr=delta,
    )
    clawback_meta: dict[str, Any] = {
        "kind": PACK_BONUS_CLAWBACK_META_KIND,
        "source": PROVIDER,
        "payment_ref": refund.payment_id,
        "refund_ref": refund.refund_id,
        # Digit STRINGS (hard rule 7): a rupee amount that goes into JSON as a number
        # comes back a float in some reader.
        "granted_inr": str(grant.amount_inr),
        "clawed_back_inr": str(delta),
    }
    if removal.splits:
        clawback_meta["lots"] = split_meta(removal.splits)
    balance = await record_entry(
        session,
        tenant_id=refund.tenant_id,
        delta=-delta,
        reason="bonus",
        ref=refund.refund_id,
        meta=clawback_meta,
        allow_negative=True,
        paired_with_inr=removal.expiry_restated_inr,
    )
    await write_audit(
        session,
        action="credit.pack_bonus_clawback",
        actor_type="system",
        tenant_id=refund.tenant_id,
        object_type="credit_ledger",
        object_id=str(grant.entry_id),
        ip=ip,
        summary={
            "source": PROVIDER,
            "payment_ref": refund.payment_id,
            "refund_ref": refund.refund_id,
            "amount_inr": str(delta),
            "balance_after_inr": str(balance.amount_inr),
            # What the lots could NOT absorb, because the bonus was already spoken. It
            # becomes wallet overdraft, and an operator reading this audit row is the only
            # person who can tell the client why their dialling stopped.
            "lot_overdraft_inr": str(removal.overdraft_inr),
        },
    )
    log.info(
        "razorpay_pack_bonus_clawed_back",
        extra={
            "tenant_id": str(refund.tenant_id),
            "payment_ref": refund.payment_id,
            "refund_ref": refund.refund_id,
        },
    )
    return delta


async def credit_refund(
    session: AsyncSession, *, refund: RefundEvent, ip: str | None = None
) -> TopUpResult:
    """Record one refund as a COMPENSATING entry on the wallet, exactly once.

    Hard rule 4: money going back to a client is a NEW `credit_ledger` entry with a
    negative delta and `reason="refund"`, never an edit of the top-up it reverses. Keyed
    on the refund id (its `ref`), so this is THE single writer whether the refund reaches
    us on the API response (`issue_refund`) or on the `refund.processed` webhook — whichever
    arrives first records it, the other is a no-op replay. Same lock-first / lookup /
    write ordering as `credit_captured_payment`.

    `allow_negative=True`, deliberately: a client may have SPENT the credit before the
    refund processed, so the compensating debit can legitimately overdraw the wallet.
    Refusing to record a refund that already happened at the provider would hide a real
    money movement — the same argument `record_entry` makes for usage recorded after a
    call. `TopUpResult.recorded` is False on a replay; `balance` is the wallet after.

    **AND IT TAKES THE CREDIT OFF THE LOTS, WHICH IT DID NOT UNTIL D-561.** The debit
    landed on `credit_ledger` alone and the purchase's lot stood untouched, which is not a
    cosmetic gap: the lots are what price a minute and what the runway is summed from, so a
    refunded client kept a phantom lot at the head of the FIFO queue and their NEXT top-up
    was drawn down at the refunded purchase's rate (`lots.read_open_lots` orders on
    `opened_at` and selects on `closed_at IS NULL` alone — a lot nobody emptied stays
    first), while `wallet.read_runway` and the low-balance email quoted minutes nobody had
    paid for. Plan invariant §2.3.1 — the balance equals `SUM(credits_remaining)` — was
    false from the moment the refund landed.

    `remove_credit_from_lots` is the one door and it is called BEFORE the ledger row, under
    the lock already held and in the same transaction, exactly as the operator adjustment
    calls it (`credit_routes`), because the row carries the answer in `meta.lots`. It needs
    no partial/full branch of its own: a refund SMALLER than the lot restates it downwards
    at its own frozen rates (which is what the client was sold, and a refund does not
    re-price what is left), and one that takes the whole purchase spends the lot off the
    queue at face value — `credits_total > 0` is a CHECK and a lot of nothing cannot be
    expressed as a restatement. An OVERDRAWN wallet needs no branch either: the credit is
    already spoken, the restatement floors the lot at zero and hands back the shortfall,
    the rest of the queue absorbs what it can, and what reaches no lot is overdraft — which
    is precisely the state the negative balance this method already allows is recording.
    """
    await lock_tenant_credits(session, refund.tenant_id)
    await _bind_claim_to_landed_refund(session, refund=refund)

    existing = await find_entry_by_ref(
        session, tenant_id=refund.tenant_id, reason="refund", ref=refund.refund_id
    )
    if existing is not None:
        if abs(existing.amount_inr) != refund.amount_inr:
            # One refund id, two amounts — a doctored replay. Refuse rather than absorb it.
            raise ProblemError.conflict(
                "refund_amount_conflict",
                "That refund is already recorded for a different amount.",
                remediation="Nothing was recorded a second time. Reconcile against the provider.",
            )
        log.info(
            "razorpay_refund_replay",
            extra={"tenant_id": str(refund.tenant_id), "entry_id": str(existing.entry_id)},
        )
        clawback = await find_entry_by_ref(
            session, tenant_id=refund.tenant_id, reason="bonus", ref=refund.refund_id
        )
        return TopUpResult(
            entry_id=existing.entry_id,
            balance=await get_balance(session, tenant_id=refund.tenant_id),
            recorded=False,
            bonus_clawed_back_inr=Decimal("0") if clawback is None else abs(clawback.amount_inr),
        )

    refund_meta: dict[str, Any] = {
        "source": PROVIDER,
        "currency": refund.currency,
        "payment_ref": refund.payment_id,
    }
    hold_key, hold = await _open_hold_of(session, refund=refund)
    if hold is not None and hold.amount_inr != refund.amount_inr:
        # Not the refund that was set aside for (a dashboard refund edited, or a claim bound
        # to a refund of another amount): the set-aside goes back where it came from and the
        # refund is taken as if nothing had been held.
        await release_refund_hold(
            session,
            tenant_id=refund.tenant_id,
            key=hold_key,
            payment_id=refund.payment_id,
            source=PROVIDER,
        )
        hold = None
    if hold is not None:
        # The hold already took this credit off the balance and the lots. It is given back
        # on the balance alone and the refund row takes it again, so neither moves twice.
        await settle_refund_hold(
            session,
            tenant_id=refund.tenant_id,
            key=hold_key,
            hold=hold,
            refund_id=refund.refund_id,
            payment_id=refund.payment_id,
            source=PROVIDER,
        )
        if hold.lots:
            refund_meta["lots"] = hold.lots
        overdraft_inr = hold.overdraft_inr
        paired_with_inr = hold.amount_inr
    else:
        # The lot this refund reverses is the one THIS PAYMENT opened, found through its
        # paid ledger row. `None` when the wallet has no such row — a refund of a payment
        # recorded before lots existed, or one that reached us without its top-up — and
        # that is a real state rather than an error: the credit then comes off the FIFO
        # queue at face value.
        paid = await find_topup(session, tenant_id=refund.tenant_id, ref=refund.payment_id)
        removal = await remove_credit_from_lots(
            session,
            tenant_id=refund.tenant_id,
            corrected_entry_id=None if paid is None else paid.entry_id,
            amount_inr=refund.amount_inr,
        )
        if removal.splits:
            refund_meta["lots"] = split_meta(removal.splits)
        overdraft_inr = removal.overdraft_inr
        paired_with_inr = removal.expiry_restated_inr
    balance = await record_entry(
        session,
        tenant_id=refund.tenant_id,
        delta=-refund.amount_inr,
        reason="refund",
        ref=refund.refund_id,
        meta=refund_meta,
        allow_negative=True,
        paired_with_inr=paired_with_inr,
    )
    written = await find_entry_by_ref(
        session, tenant_id=refund.tenant_id, reason="refund", ref=refund.refund_id
    )
    assert written is not None, "the row was inserted in this transaction"

    await write_audit(
        session,
        action="credit.refund",
        actor_type="system",
        tenant_id=refund.tenant_id,
        object_type="credit_ledger",
        object_id=str(written.entry_id),
        ip=ip,
        summary={
            "source": PROVIDER,
            "refund_ref": refund.refund_id,
            "payment_ref": refund.payment_id,
            "amount_inr": str(refund.amount_inr),
            "balance_after_inr": str(balance.amount_inr),
            # What no lot could absorb, because the credit was already spent. It is the
            # wallet overdraft this refund created, and nothing else tells an operator that
            # the client's dialling is about to stop.
            "lot_overdraft_inr": str(overdraft_inr),
        },
    )
    log.info(
        "razorpay_refund_recorded",
        extra={"tenant_id": str(refund.tenant_id), "entry_id": str(written.entry_id)},
    )
    # Money back on a paid account moves nothing back; an operator decides (D-859).
    await alert_payment_reversed(
        session,
        tenant_id=refund.tenant_id,
        kind="refund",
        payment_ref=refund.payment_id,
        reversal_ref=refund.refund_id,
    )

    # The bonus this refund reverses, in the SAME transaction as the refund itself, so a
    # wallet can never hold a pack's bonus without the purchase that earned it — the mirror
    # of the invariant `credit_captured_payment` keeps when it grants the two together.
    clawed_back = await _claw_back_pack_bonus(session, refund=refund, ip=ip)
    if clawed_back > 0:
        balance = await get_balance(session, tenant_id=refund.tenant_id)
    return TopUpResult(
        entry_id=written.entry_id,
        balance=balance,
        recorded=True,
        bonus_clawed_back_inr=clawed_back,
    )


async def _open_hold_of(
    session: AsyncSession, *, refund: RefundEvent
) -> tuple[str, OpenRefundHold | None]:
    """The open hold this refund settles, and its key: the hold of the claim bound to it,
    else the hold a dashboard refund's `refund.created` wrote. The returned key is the
    claim's when there is a claim, so a release writes under it."""
    claim_key = (
        await session.execute(
            text(
                "SELECT refund_key FROM refund_intents WHERE tenant_id = :tid "
                "AND refund_ref = :rid ORDER BY failed_at NULLS FIRST, created_at LIMIT 1"
            ),
            {"tid": refund.tenant_id, "rid": refund.refund_id},
        )
    ).scalar()
    keys = [dashboard_hold_key(refund.refund_id)]
    if claim_key is not None:
        keys.insert(0, claim_hold_key(str(claim_key)))
    for key in keys:
        hold = await open_refund_hold(session, tenant_id=refund.tenant_id, key=key)
        if hold is not None:
            return key, hold
    return keys[0], None


async def hold_dashboard_refund(
    session: AsyncSession, *, refund: RefundEvent, paid_entry_id: UUID
) -> bool:
    """Set aside the credit of a refund made on the provider's dashboard that has not
    processed yet. Nothing when it already processed (the refund row is on the ledger) or
    already failed (`release_dashboard_refund_hold` marked it)."""
    await lock_tenant_credits(session, refund.tenant_id)
    if await find_entry_by_ref(
        session, tenant_id=refund.tenant_id, reason="refund", ref=refund.refund_id
    ):
        return False
    return await hold_refund(
        session,
        tenant_id=refund.tenant_id,
        key=dashboard_hold_key(refund.refund_id),
        amount_inr=refund.amount_inr,
        payment_id=refund.payment_id,
        paid_entry_id=paid_entry_id,
        source=PROVIDER,
    )


async def release_dashboard_refund_hold(session: AsyncSession, *, refund: RefundEvent) -> bool:
    """A dashboard refund failed: give back what its `refund.created` set aside, or, if
    that event has not arrived, mark the refund so it never sets anything aside."""
    await lock_tenant_credits(session, refund.tenant_id)
    if await find_entry_by_ref(
        session, tenant_id=refund.tenant_id, reason="refund", ref=refund.refund_id
    ):
        return False
    return await release_refund_hold(
        session,
        tenant_id=refund.tenant_id,
        key=dashboard_hold_key(refund.refund_id),
        payment_id=refund.payment_id,
        source=PROVIDER,
        mark_unheld=True,
    )


async def issue_refund(
    *, tenant_id: UUID, payment_id: str, amount_inr: Decimal, idempotency_key: str
) -> ProviderRefund:
    """Call the provider to refund a payment. NO DB session is held across this network
    call (BACKEND-PATTERNS §5: never a database lock across a provider request) — the
    caller records the compensating entry with `credit_refund` afterwards, in its own
    transaction, and idempotently on the refund id.

    Gated on `creates_orders` (the API secret), because a refund is a server-to-server
    call exactly like an order; a deployment without the secret refuses here rather than
    at the vendor boundary. The tenant is written into the refund's `notes` so a later
    `refund.processed` webhook can attribute it the same way a payment is attributed.
    """
    capability = payment_capability()
    if not capability.available:
        raise payments_not_configured(capability.reason)
    if not capability.creates_orders:
        # The same missing-API-secret state as an order (`no_api_secret`). A webhook can
        # still credit a wallet, but issuing a refund needs the secret.
        raise payments_not_configured(capability.orders_reason)

    notes = {NOTES_TENANT_KEY: str(tenant_id)}
    return await razorpay_orders().create_refund(
        payment_id=payment_id, amount_inr=amount_inr, notes=notes, idempotency_key=idempotency_key
    )


def failed_payment_summary(envelope: Any) -> dict[str, str]:
    """The loggable facts of a `payment.failed` event — ids and error CODES only.

    A failed payment moves no money, so there is nothing to extract into a typed shape and
    nothing to credit; this exists so an operator can SEE failures. It returns only
    identifiers and the vendor's error CODE (a short machine token, not PII and not the
    free-text `error_description`, which is vendor prose we neither log nor forward — hard
    rule 6). Everything is best-effort: a field it cannot read is simply absent.
    """
    out: dict[str, str] = {}
    entity: Any = None
    if isinstance(envelope, dict):
        payload = envelope.get("payload")
        if isinstance(payload, dict):
            payment = payload.get("payment")
            if isinstance(payment, dict):
                entity = payment.get("entity")
    if isinstance(entity, dict):
        for key in ("id", "order_id", "error_code", "error_reason", "error_source"):
            value = entity.get(key)
            if isinstance(value, str) and value:
                out[key] = value
    return out


@dataclass(frozen=True, slots=True)
class PaymentAttemptIds:
    """The three identifiers an event needs to reach a `topup_attempts` row."""

    tenant_id: UUID
    order_id: str
    payment_id: str | None


def payment_attempt_ids(
    envelope: Any, *, tenant_hint: UUID | None = None
) -> PaymentAttemptIds | None:
    """Which top-up attempt an event belongs to, or None when it cannot be told.

    NONE IS A REAL AND EXPECTED ANSWER, and it is why this returns rather than raises.
    Nothing that reads it moves money: `topup_attempts` is a narrative and the ledger is
    the record, so the only thing lost when the ids cannot be read is that a row keeps
    saying "settling" until `PENDING_GRACE_HOURS` turns it into "unfinished" — a slightly
    staler word on a screen, which is exactly the cost `billing/wallet.py` argues that
    table is allowed to pay. Refusing a `payment.failed` event instead would make the
    provider retry a failure for ever.

    It reads the SAME entity path and the SAME `notes[NOTES_TENANT_KEY]` as
    `extract_captured_payment`, deliberately — so this is not a second, independent
    reading of the documented payload, it is the same one. A change to that
    contract changes both functions at once. `order_id` is the field
    the captured extractor does NOT keep, and it is the one this needs: it is the only
    identifier our own attempt row holds before money arrives.
    """
    entity: Any = None
    if isinstance(envelope, dict):
        payload = envelope.get("payload")
        if isinstance(payload, dict):
            payment = payload.get("payment")
            if isinstance(payment, dict):
                entity = payment.get("entity")
    if not isinstance(entity, dict):
        return None
    order_id = entity.get("order_id")
    if not isinstance(order_id, str) or not order_id.strip():
        # WITHOUT AN ORDER ID THERE IS NOTHING TO KEY ON. `settle_attempt` finds a row by
        # (tenant, order id) and nothing else, because that is the only identifier our own
        # row holds before money arrives.
        return None
    raw_tenant = note(entity.get("notes"), NOTES_TENANT_KEY)
    if raw_tenant is None and tenant_hint is not None:
        raw_tenant = str(tenant_hint)
    try:
        tenant_id = UUID(str(raw_tenant))
    except (TypeError, ValueError):
        return None
    payment_id = entity.get("id")
    return PaymentAttemptIds(
        tenant_id=tenant_id,
        order_id=order_id.strip(),
        payment_id=(
            payment_id.strip() if isinstance(payment_id, str) and payment_id.strip() else None
        ),
    )


__all__ = [
    "API_VERSION_PATH",
    "AUTHORIZED_EVENT",
    "BASE_URL",
    "CAPTURED_EVENT",
    "CREDIT_EVENTS",
    "DISPUTE_EVENTS",
    "EVENT_ID_HEADER",
    "INTENT_REPLAY_WINDOW",
    "KEY_ID_PREFIX",
    "LEGACY_NOTES_PREFIX",
    "MODE_MISMATCH_REASON",
    "NOTES_PACK_KEY",
    "NOTES_TENANT_KEY",
    "NO_API_SECRET_REASON",
    "NO_KEY_REASON",
    "NO_PROVIDER_REASON",
    "NO_WEBHOOK_SECRET_REASON",
    "ORDERS_PATH",
    "ORDER_PAID_EVENT",
    "PAYMENTS_PATH",
    "PAYMENT_FAILED_EVENT",
    "PROVIDER",
    "PROVIDER_CREATES_ORDERS",
    "PROVIDER_NOT_IMPLEMENTED_REASON",
    "RECEIPT_MAX_LEN",
    "REFUND_CREATED_EVENT",
    "REFUND_FAILED_EVENT",
    "REFUND_MAY_HAVE_MOVED_CODES",
    "REFUND_PATH_SUFFIX",
    "REFUND_PROCESSED_EVENT",
    "REFUND_PROCESSING_DAYS",
    "REFUND_REJECTED_CODE",
    "SIGNATURE_HEADER",
    "SUBSCRIBED_EVENTS",
    "SUPPORTED_CURRENCY",
    "TEST_MODE_IN_PRODUCTION_REASON",
    "TOKEN_EVENTS",
    "CapturedPayment",
    "PaymentAttemptIds",
    "PaymentCapability",
    "ProviderOrder",
    "ProviderRefund",
    "RazorpayOrders",
    "RefundClaim",
    "RefundEvent",
    "RefundInFlight",
    "TopUpResult",
    "bind_refund_claim",
    "claim_of_failed_refund",
    "claim_refund",
    "claimed_refund_total_inr",
    "committed_refund_total_inr",
    "credit_captured_payment",
    "credit_refund",
    "event_name",
    "extract_captured_payment",
    "extract_refund",
    "failed_payment_summary",
    "find_topup",
    "hold_dashboard_refund",
    "inr_to_paise",
    "issue_refund",
    "note",
    "online_payments_available",
    "paise_to_inr",
    "payment_attempt_ids",
    "payment_capability",
    "payment_mode_problem",
    "payment_order_id",
    "payments_not_configured",
    "razorpay_api_secret",
    "razorpay_orders",
    "refund_idempotency_key",
    "refundable_of_payment",
    "refunded_total_inr",
    "refunds_in_flight",
    "release_dashboard_refund_hold",
    "release_refund_claim",
    "topup_receipt",
    "unspent_credit_of_payment",
    "verify_checkout_signature",
    "verify_signature",
]
