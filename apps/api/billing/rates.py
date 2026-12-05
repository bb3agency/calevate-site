"""The TTS cost model for TWO voice tiers, the in-call / dashboard LLM cost model, and
the two per-minute COST FLOORS the credit-pack card is judged against.

TWO VOICE TIERS, TWO COST SHAPES (D-547, 7 Sep 2026 — supersedes the un-numbered
single-tier voice decision that used to head this file)
--------------------------------------------------------------------------------------
A client's agent speaks with one of two voices, and the tier is a property of the AGENT —
DERIVED from the chosen voice's `provider` and stored nowhere (plan §3.3: a second column
could disagree with the voice, so there is not one; invariant 7 is Phase C's test):

* **`clear`** — the VALUE rung. On ThinnestAI it is the platform's own voice band
  (D-688). Its base floor is struck at a PER-CHARACTER scalar (`TTS_INR_PER_10K_CHARS`),
  whose worst-case per-call-minute cost is the top of TRD §10.1's assumed speaking band,
  and it is one of the four legs summed into `SELF_SERVE_COST_FLOOR_INR_PER_MIN`.
* **`studio`** — Sonic 3.5, a MONTHLY SUBSCRIPTION with an included allotment and an
  OVERAGE past it, with no pay-as-you-go option (Tinmaz correspondence, 9 Sep 2026, in
  `docs/evidence/cartesia-tts-verification-2026-09-06.md` ADDENDUM 3). A subscription has
  no per-minute price until a VOLUME is named, so `cartesia_cost_inr_per_call_minute(v)` is
  the honest cost figure and `CARTESIA_COST_FLOOR_INR_PER_MIN` is the worst MARGINAL cost —
  what one more minute costs on the dearest plan we can be on. ⚠ The floor was ₹4.3639
  until 9 Sep 2026, which was the plan's BEST per-minute price at a volume this platform
  has never run; the block beside the constant records what was wrong with it and why.

`cost_floor_inr_per_min(voice)` is the one door to either floor. The credit-pack card
(`billing/credit_packs.py`) carries a Clear AND a Studio rate on every pack, and each
is judged against its own floor — `rate_margin` below is the verdict, the same
refuse-below-cost / warn-below-target posture `committed_plan_margin` already applies to a
bundle (D-469). **A voice tier is never a bill**: what a Cartesia call actually COSTS us
per character is Phase D's `TtsPriceAttestation`; everything here is the margin MODEL.

**THE CARD IS JUDGED AGAINST THE FLOORS OF THE ENGINE THE DEPLOYMENT RUNS (D-681).** At a
flat ₹4.00 the Clear column is judged against ThinnestAI's band floor, and a Studio rung
against ThinnestAI's own-voice floor; any other engine is judged at the base pair. Every
figure here is DERIVED;
the guard REFUSES below cost and only REPORTS below target, so do not "fix" a below-target
row by moving the floor.

The two tiers are chosen per agent, each at its own price, and one is never a fallback for
the other.

`SURFACES §2b`'s "never silently upgrade a degraded call" rule survives only where it still
has meaning: the PLAN's two overage-rate slots (`plans.overage_rate` /
`overage_rate_second`) in `billing/service.py`. Those are a founder pricing lever, not a
voice quality, and the second rate is NULL on every plan today.

WHAT THE ENGINE STILL DOES NOT REPORT
-------------------------------------
**The engine does not report which voice actually synthesized a call**, and that fact is
unchanged by the collapse — `ExecutionSnapshot` carries no TTS model and no character
count, and no adapter parses one. It no longer threatens a BILL (there is one rate,
so a silent fallback could only be to the same voice at the same price), but it remains a
true, greppable engine-capability fact: `ENGINE_REPORTS_TTS_MODEL` stays False. The vendor
DOES publish a `usage_breakdown` block (`synthesizer_model`, `synthesizer_characters`) in
its spec, but as an ORPHAN schema referenced by no path — VERIFIED-VENDOR-REPO prose, not
VERIFIED-OAS — so `ExecutionSnapshot` still has no field for it and D-358 (a live capture on
OPERATIONS §2 gate 7) is still what would turn a synthesizer count into a measurement.

Money is NUMERIC INR (hard rule 7): no float ever appears here, and the one rounding
decision is ROUND_HALF_UP at NUMERIC(12,4), the storage precision of `unit_cost_paid`.
Note this is NOT `billing.service.to_paise` — that quantizes a RUPEE amount for a human
to read at 2dp; a unit price is stored at 4dp and must not be pre-rounded to paise.

THIS MODULE IS THE HOME OF THE TWO ROUNDING FACTS, for every writer and every reader
--------------------------------------------------------------------------------------
`MONEY_Q` (the storage quantum) and `ROUNDING` (the mode) live here because this is the
LOWEST money module in the import graph: `billing.service` imports this one, so the
constants cannot live there without a cycle. `service.PAISE` is a different quantum for
a different job (a rupee amount a human reads at 2dp) and stays where it is; `service
.ROUNDING` is now this name, re-exported, so there is exactly one mode in the tree.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from functools import lru_cache
from types import MappingProxyType
from typing import Final, Literal, cast

from calevate_shared.config import OWN_KEY_ENGINES
from calevate_shared.engine import (
    AZURE_OPENAI_DEFAULT_MODEL,
    EMBEDDING_MODELS,
    LLM_MODELS,
    SELECTABLE_LLM_MODELS,
)
from calevate_shared.model_lifecycle import TtsProvider

from apps.api.billing.models import MONEY
from apps.api.billing.own_stack_costs import minute_parts, parts_total

# THE BASE CLEAR FLOOR'S PER-CHARACTER RATE. Per 10,000 characters, INR. NUMERIC.
#
# ₹27.00 per 10,000 characters: a published Text to Speech list rate (VENDOR-PUBLISHED,
# read by the founder on 19 Sep 2026 and relayed; D-629). It prices the base cost model only —
# `tts_inr_per_call_minute`, `clear_cost_floor_inr_per_min_at`,
# `SELF_SERVE_COST_FLOOR_INR_PER_MIN`, TRD §10.1's per-call-minute cell and
# `scripts/check_docs_drift.py` §4b. It is NOT `unit_cost_paid` (hard rule 7):
# no minute is billed at it.
#
# A scalar and not a mapping: the Studio rung (Cartesia Sonic 3.5) is a monthly
# SUBSCRIPTION whose marginal per-character figure (`CARTESIA_MARGINAL_TTS_INR_PER_10K_CHARS`)
# is the overage past the allotment, and a mapping would let a reader price a Cartesia
# character as if it were metered.
TTS_INR_PER_10K_CHARS: Final[Decimal] = Decimal("27.0000")

# TRD §10.1's ASSUMED speaking rate — the band the whole TTS line is priced from, and the
# one figure in the cost model that no vendor rate card can supply. §10.1 says it in its
# own words: *"the agent speaks 40-60% of a call, at ~900 characters/minute of actual
# speech → 360-540 TTS characters per call-minute. That ratio is itself unmeasured"*.
# 360 = 0.40 x 900 and 540 = 0.60 x 900, chars of agent speech per minute of CALL.
#
# WHY IT IS A CONSTANT AND NOT A SENTENCE. It is a FALLBACK, not a fact: it is what the
# cost floor rests on until `billing/tts_speaking_rate.py` has read enough real calls to
# replace it, and the board that publishes the measurement prints this band beside it so
# an operator can see what the number displaced. A band quoted in prose in two places
# is the D-102/D-105 drift class on the axis that moves the most money
# (₹0.27-0.40/min of a ₹3.70 floor), so `scripts/check_docs_drift.py` §4e diffs this
# pair against §10.1's sentence in both directions. Chars per call-minute, as Decimal so
# the ₹/min it implies is computed in the same arithmetic as every other rupee here.
TTS_ASSUMED_CHARS_PER_CALL_MINUTE: Final[tuple[Decimal, Decimal]] = (
    Decimal("360"),
    Decimal("540"),
)

# Whether the engine's execution payload names the synthesizer model that served a call.
# A greppable capability constant (the honesty device `scripts/check_docs_drift.py` §5 and
# `tests/capability_claim_guard_test.py` verify against prose), discovered by AST, not a
# hand-listed registry. It guards no bill: from Phase B a client's minute is priced at the
# lot's rate for the AGENT's own voice tier (D-547, plan §2.3.7), which is a fact about our
# `agents` row and not about what the engine reports — so an engine that silently fell back
# to a cheaper voice would cost us LESS than the client paid for, never more, and the
# publish read-back (`agents/verification.py`, Phase C.5) is what is being built to detect
# the fallback. It stays False because it is still a true statement about the engine (see
# the module docstring: the `usage_breakdown` block is an orphan schema our snapshot has no
# field for). Flip it only when a captured payload proves the model is reported (D-358,
# OPERATIONS §2 gate 7).
ENGINE_REPORTS_TTS_MODEL = False

# Whether the ENGINE tells us which TTS model generation synthesized a given call. False:
# `ExecutionSnapshot` carries no synthesizer field, and no dashboard reading can change
# what a webhook payload contains. D-358 (a live capture on OPERATIONS §2 gate 7) is the
# only thing that flips it.
ENGINE_TTS_MODEL_GENERATION_VERIFIED = False


# --- THE STT LEG: priced per unit of AUDIO TIME, not per character --------------------
#
# The SECOND half of the speech rate card, and until now the half with no code home at
# all. The ₹30/hour figure lived in TRD §10.1 prose and, blended with four other legs,
# inside `SELF_SERVE_COST_FLOOR_INR_PER_MIN` — so a vendor price move could land in the
# doc with nothing in code to notice, or here with nothing in the doc to notice. That is
# the D-103/D-105 shape arriving on the money axis one leg over from where
# `scripts/check_docs_drift.py` §4b already guards the TTS rate; §4d guards this one now,
# in both directions and across §10.1's two spellings of it (₹/hour and ₹/minute).
#
# ⚠ **EVIDENCE CLASS: VENDOR-PUBLISHED (Sarvam dashboard Model Catalogue,
# `indus.sarvam.ai/model-catalogue` and `indus.sarvam.ai/pricing/buy-credits`, read by the
# founder on 27 Aug 2026 and relayed here).** The catalogue prices **both `saaras:v3` and
# `saaras:v4` at ₹30 per hour of audio** — the same rate on both model versions, so a
# version move does not move this number — and ₹45/hour with diarization. This is a
# first-party reading with a named reader and a date; it is NOT a page this container
# fetched (see the egress note above, still true). TRD §10.1's own "verified rate" label at
# `docs/TRD.md:1395` was, until that reading, a repo-internal claim standing on itself,
# which hard rule 11 says is not evidence; it now stands on the reading.
#
# **THE DIARIZATION RATE IS DELIBERATELY NOT A CONSTANT HERE.** ₹45/hour is real and sits
# on the same card, but nothing in this repository enables diarization: a case-insensitive
# scan of `apps/`, `packages/`, `scripts/` and `docs/` for `diariz` finds exactly one hit —
# the TRD row itself. Pricing a feature we do not turn on would put a figure in the margin
# model that no call can produce, and the first reader to find it would reasonably assume
# we are billed it. It becomes a constant the day something asks the transcriber for
# speaker labels, and not before.
STT_INR_PER_HOUR: Final[Decimal] = Decimal("30.0000")  # Saaras (STT + Translate)

#: Seconds per hour, named because two functions below divide by it and a bare `3600` in
#: either is where a units error hides — this module's whole subject is that a rate has a
#: unit attached to it.
_SECONDS_PER_HOUR = Decimal("3600")

#: Minutes per hour, named for the same reason: TRD §10.1 states this rate in BOTH
#: spellings and the per-minute one is DERIVED here rather than restated as a second
#: constant. A literal `Decimal("0.50")` beside the hourly figure would be exactly the
#: two-homes-for-one-fact defect §4d exists to catch, living inside the module §4d reads.
_MINUTES_PER_HOUR = Decimal("60")

_CHARS_UNIT = Decimal("10000")

# The storage quantum, DERIVED from the column rather than restated beside it. `MONEY` is
# `Numeric(12, 4)` (billing/models.py), so this is `Decimal("0.0001")` — and it is spelled
# as a derivation because the literal was already living in three places (here, the
# metering writer, the fake adapter) and a scale change would have had to be found in all
# of them. Reading the scale off the type means the quantum cannot be wrong about the
# column it is quantizing FOR.
MONEY_Q = Decimal(1).scaleb(-(MONEY.scale or 0))

# THE rounding mode for every money quantization in this repository, passed EXPLICITLY at
# every call site and never inherited. `Decimal.quantize()` with no mode uses the ambient
# `decimal` context, whose default is ROUND_HALF_EVEN (banker's rounding) and which is
# process-global and mutable by any library in the image — a rupee that changes because
# somebody else changed a global is not an amount we can defend. ROUND_HALF_UP is the
# convention an Indian tax invoice is checked against.
#
# `tests/money_rounding_mode_test.py` scans the tree for a `quantize` that omits it.
ROUNDING = ROUND_HALF_UP


# --- CAN THE LEDGER HOLD THIS RATE? (the sub-paise question, asked once) ---------------
#
# `unit_cost_paid` is `NUMERIC(12,4)`, so the smallest non-zero figure it holds is
# ₹0.0001 per unit of `qty` and every rate struck finer than that is rounded ON THE WAY
# IN. This repository has already answered that question four times, each time the same
# way and each time in a comment rather than in code:
#
#   * `ai_assist_ktok_*` — per THOUSAND tokens, because `gpt-4o-mini` input is ₹0.0000143
#     a token and a per-token rate stores as `0.0000` (billing/models.py).
#   * `tts_kchars` — per THOUSAND characters, because the attested Cartesia plan rate is
#     ₹0.0034496 a character and a per-character rate meters our own TTS cost 1.4% light
#     (billing/models.py, D-547).
#   * `llm_ktok_*` — per THOUSAND tokens, for the first of those reasons, on the former
#     owned runtime's leg (D-592; no longer written).
#   * `stt_min` — per MINUTE of audio, because the Saaras card is ₹0.008333… a second and
#     a per-second rate meters our own STT cost 0.4% light (billing/models.py, D-638).
#
# THE HOUSE PATTERN IS THEREFORE *SCALE THE UNIT UNTIL THE RATE FITS*, not widen the
# column. It is the right pattern and it stays: `usage_events` is append-only under hard
# rule 4, so a scale change is a migration against frozen history that re-reads every
# closed month, and it would buy nothing the `k`-prefix has not already bought.
#
# WHAT WAS MISSING IS THE CHECK. Each of those decisions was made by a human doing
# the arithmetic by hand at the moment a unit was invented, and nothing re-does it when a
# rate MOVES underneath a unit that already exists. The live path for that is not
# hypothetical: `platform_tts_prices.inr_per_1k_chars` and `platform_model_prices
# .{input,output}_usd_per_mtok` are `NUMERIC(12,6)`, so an operator can attest a figure
# with two more decimal places than the ledger can hold, and today it is simply rounded
# with nobody told. The next vendor, tier or promotional discount arrives the same way.
#
# So the arithmetic lives here, beside the quantum it is about, and the seams that accept
# a rate call it (`ops/model_pricing.attest_price`, `attest_tts_price`);
# `tests/rate_precision_test.py` walks every rate this repository strikes today.


#: How far a STRUCK PER-UNIT RATE may be distorted by landing in `NUMERIC(12,4)`, as a
#: FRACTION of the rate itself — 1%.
#:
#: RELATIVE and not absolute, because absolute is the wrong question: half a quantum
#: (₹0.00005) is nothing against a ₹2.70/1k TTS rate and is 5% of a rate struck at
#: ₹0.0010. It is the fraction that tells you whether the unit was scaled far enough.
#:
#: **WHY 1%, AND WHAT IT IS NOT.** It is not a tolerance anybody is happy to lose: every
#: rate this repository strikes today clears it by a wide margin (worst is
#: `gemini-2.5-flash-lite` input at +0.36%, and the whole TTS card is under 0.01%), so
#: this is a TRIPWIRE for a rate whose unit is wrong by a factor of ten, not a budget to
#: be spent down. A figure that fails it does not need a wider column — it needs the unit
#: it is quoted in multiplied, which is what the three `k`-prefixed units above are.
#: Deliberately not 0%: the exchange-rate conversion in `_usd_mtok_to_inr_ktok` makes an
#: exact 4-decimal landing a coincidence, and a guard that fires on every honest price is
#: one that gets waived.
LEDGER_RATE_ERROR_BUDGET: Final[Decimal] = Decimal("0.01")


def ledger_rate_error(rate: Decimal) -> Decimal:
    """What fraction of `rate` is lost or gained when `unit_cost_paid` stores it.

    Returns `|stored - rate| / rate`, both as `Decimal` (hard rule 7 — this is a figure
    about money and a float here would be measuring rounding error with rounding error).

    A rate that quantizes to exactly ZERO returns `1` — the whole of it is lost — rather
    than dividing by the stored value. That is the case the three `k`-prefixed units were
    invented for and it must be the worst score this function can give, not an
    ``InvalidOperation`` the caller has to know about.

    A non-positive rate is refused rather than scored: every seam that reaches here has
    already refused zero and negative with its own operator-facing message (a zero meters
    a real leg as free while looking like a working one), so reaching this with one is a
    caller that skipped its own validation, and returning a number would hide that.
    """
    if rate <= 0:
        raise ValueError("a rate must be strictly positive to be scored for ledger precision")
    stored = rate.quantize(MONEY_Q, rounding=ROUNDING)
    if stored == 0:
        return Decimal(1)
    return abs(stored - rate) / rate


def rate_is_meterable(rate: Decimal) -> bool:
    """Does `rate` survive `NUMERIC(12,4)` within `LEDGER_RATE_ERROR_BUDGET`?"""
    return ledger_rate_error(rate) <= LEDGER_RATE_ERROR_BUDGET


def assert_rate_is_meterable(rate: Decimal, *, subject: str, unit: str) -> Decimal:
    """Return `rate` unchanged, or RAISE naming the unit that is quoted too small.

    Returns the rate rather than the quantized value ON PURPOSE. The quantization belongs
    to the ledger's INSERT, which happens once, at the column; handing back a rounded
    figure here would make this a second rounding site and give two callers two spellings
    of one number — the D-103 shape this module has paid for. This function decides
    whether a rate may be accepted at all; it does not transform it.

    The message names the UNIT because the unit is the fix. There is no code change that
    makes ₹0.00008 per character storable in this column, and widening the column is a
    migration against an append-only ledger's frozen history; multiplying the unit by a
    thousand costs one constant.
    """
    error = ledger_rate_error(rate)
    if error <= LEDGER_RATE_ERROR_BUDGET:
        return rate
    stored = rate.quantize(MONEY_Q, rounding=ROUNDING)
    raise ValueError(
        f"{subject} is struck at {rate} per {unit}, which usage_events.unit_cost_paid "
        f"(NUMERIC(12,4)) stores as {stored} — {error * 100:.2f}% away from the figure "
        f"quoted, against a budget of {LEDGER_RATE_ERROR_BUDGET * 100:.0f}%. The column is "
        "append-only frozen history and is not the thing to widen: quote the rate in a "
        "larger unit (per thousand, per ten thousand) the way tts_kchars, llm_ktok_* and "
        "ai_assist_ktok_* already are, so the stored figure is the figure."
    )


# --- the LLM leg, which stopped being free (D-400) and now has TWO prices (D-410) ----
#
# D-36 priced the in-call LLM leg at ₹0.00 because Sarvam 105B is free per token, and
# TRD §10 has reasoned the whole margin from that zero since. D-400 ended the zero by
# moving the leg to a paid account; D-410 moved it again, to Azure OpenAI (South India then,
# `eastus2` since D-449). THE REGION MOVE DID NOT MOVE THESE NUMBERS and deliberately was
# not made an excuse to re-derive them: they are the same GLOBAL STANDARD list prices
# `LLM_MODELS[model].price` has always carried, and the gap between that and what we
# actually buy — a Regional Standard deployment, reported at roughly 5-10% more — is still
# carried as an unpaid gate rather than folded in as a multiplier. Whether Azure's regional
# list differs between `southindia` and `eastus2` is a question the first invoice answers
# (OPERATIONS §2); inventing a factor for it here would make every derived figure in
# TRD §10 unfalsifiable, which is the exact failure that gate exists to avoid.
# This block is where the replacement number comes from, in the same shape as the TTS
# card above: one statement of the vendor's price, everything else derived, and the doc
# that quotes it checked against it.
#
# **WHAT D-410 CHANGED HERE IS NOT THE PRICE, IT IS THE ARITY.** Until it, one model
# shipped and one pair of numbers described the whole leg, so a cost function needed no
# argument to know what it was pricing. Now `Settings.azure_openai_model` is a LIVE
# console switch between `gpt-4o-mini` and `gpt-4.1-mini`, and `gpt-4.1-mini` costs 2.7x
# the default on BOTH legs. So EVERY function below takes the model EXPLICITLY and none
# of them has a default: a cost function that silently priced the shipped default while
# the deployment ran the other model would under-report the leg by 63% on every call and
# would look correct in every test that never flipped the switch. That is a metering
# defect with no other detector, and the shape of it — one identifier changing under a
# constant nobody re-derived — is D-103/D-105 arriving on the money axis for the third
# time. `tests/llm_cost_model_test.py` is what keeps the defaults off.
#
# ⚠ **NOTHING IS BILLING THE IN-CALL LEG, AND THAT IS NOT AN OVERSIGHT — IT IS
# PERMANENT.** WE CANNOT SEE THE TOKENS: `CostBreakdown` carries a per-leg cost in the
# engine's currency and, on a BYOK leg, the engine pays nothing and reports nothing —
# which is exactly the blindness `ENGINE_REPORTS_TTS_MODEL` documents one section up,
# arriving on a second leg. The truth will be the AZURE invoice, per subscription and not
# per tenant, and it will read HIGHER than these numbers by the regional-deployment
# premium that `LLM_MODELS[model].price` deliberately does not fold in. So these
# constants price the DECISION (TRD §10's unit economics, the margin a founder is
# choosing) and deliberately do not pretend to meter a call. The DASHBOARD leg is
# different and is metered for real — `billing/ai_quota.py` prices it from this table.

#: ₹95 = US$1.00: the ONE rate every frozen USD→INR conversion in this repository is struck
#: at — vendor LLM list prices, the engine fee in the per-minute cost model, and the Cartesia
#: plan fees and overage in the Studio floors and the refusal bound (D-768).
#:
#: **EVIDENCE CLASS: FOUNDER DECISION, NOT A MARKET READING** (founder, 14 Oct 2026). It is a
#: planning rate set deliberately at or above the market so the dollar legs of every margin are
#: priced conservatively; it is not a quote from RBI, FBIL or anyone else, and must not be
#: described as one. One rate rather than one per card, so a floor that sums a dollar engine
#: fee with dollar TTS is not secretly a comparison of two exchange rates.
#:
#: It reaches `usage_events.unit_cost_paid` for a dashboard assist: `_usd_mtok_to_inr_ktok`
#: converts both the catalogue card and an operator's attested USD invoice figure, so
#: `llm_inr_per_ktok` is this constant times an attested price. It cannot mis-bill a client for
#: calling (`usage_summary` prices minutes at the plan's own rupee rate); what it moves is money
#: we absorb and the rupee allowance (`AI_QUOTA_INR`) an assist is measured against.
#:
#: NOT `Settings.usd_inr_rate` and NOT the live quote (`core/fx.usd_inr_rate_now`). Those
#: convert a CALL's engine cost at capture and are stamped into `usage_events.meta`; this is
#: the rate a price is planned at. Reading the live rate here would make every "about N
#: assists" figure, every TRD §10 margin and the card's refusal bound move with a currency
#: feed — a card recordable today and refused tomorrow on an FX tick alone, which is the
#: opposite of a number a person can plan around. Live-rate figures are published beside the
#: card instead (`cartesia_cost_floor_inr_per_min_at(<published quote>)`).
PLANNING_USD_INR: Final[Decimal] = Decimal("95")


def usd_mtok_to_inr_ktok_exact(usd_per_mtok: Decimal) -> Decimal:
    """USD per MILLION tokens -> rupees per THOUSAND, EXACT — before any quantization.

    The arithmetic `_usd_mtok_to_inr_ktok` does and then rounds, factored out so that the
    precision guard (`assert_rate_is_meterable`) can score the figure the ledger is about
    to round rather than the figure it has already rounded. Extracted rather than
    re-spelled at the call site: `usd * fx / 1000` written twice is two places for the
    exchange rate or the unit to drift, which is the defect the one-conversion rule in
    `_usd_mtok_to_inr_ktok`'s own docstring exists to prevent.
    """
    return usd_per_mtok * PLANNING_USD_INR / Decimal("1000")


def _usd_mtok_to_inr_ktok(
    *, input_usd: Decimal, output_usd: Decimal | None
) -> Mapping[str, Decimal]:
    """USD per MILLION tokens -> `{"in": ₹, "out": ₹}` per THOUSAND, at `PLANNING_USD_INR`.

    `output_usd=None` — a model the vendor bills no output leg for, which is every EMBEDDING
    model (D-608) — renders `"out"` as an exact quantized ZERO rather than omitting the key.
    The shape stays two-legged on purpose: `record_ai_assist_usage` writes one
    `ai_assist_ktok_out` row per assist whatever the model, at `qty = 0` for an embedding, and
    a mapping that dropped the key would turn that into a `KeyError` on a metering path
    instead of a ₹0.0000 line an operator can see on the ledger.

    ONE conversion, two callers — the catalogue reference table and the operator attestation
    — because a second spelling of `usd * fx / 1000` is a second place for the exchange rate
    or the unit to drift, and the two figures are meant to be COMPARABLE (the console shows
    them side by side so an operator can see what their invoice says against what the vendor
    lists). Four decimals because `unit_cost_paid` is NUMERIC(12,4): a price this ledger
    cannot store is a price it cannot honour.
    """
    return MappingProxyType(
        {
            leg: (
                # `rounding=` even on a zero, which cannot round: `money_rounding_mode_
                # test` refuses an ambient-context `quantize()` anywhere in shipped code,
                # and it is right to refuse this one too — an exemption for "this literal
                # happens to be exact" is an exemption the next author copies onto a
                # literal that is not.
                Decimal("0").quantize(MONEY_Q, rounding=ROUNDING)
                if usd is None
                else usd_mtok_to_inr_ktok_exact(usd).quantize(MONEY_Q, rounding=ROUNDING)
            )
            for leg, usd in (("in", input_usd), ("out", output_usd))
        }
    )


#: THE CATALOGUE REFERENCE CARD, in rupees per THOUSAND tokens: every model this repository
#: permits on merit, at the vendor's PUBLISHED LIST price (`LLM_MODELS[model].price`) and the
#: one exchange rate above.
#:
#: ⚠ **IT IS NOT WHAT ANYTHING IS BILLED AT.** Read `LlmPrice` in the portability contract
#: for the full argument; the short form is that a list price is not what an account pays —
#: Azure's Regional Standard is vendor-confirmed at +10% on the figures below, Gemini's
#: 3.6/3.7 Flash step 2x on 1 Jan 2027, and negotiated rates and promotional tiers are
#: invisible on any page. The BILLING figure is `llm_inr_per_ktok`, which reads an operator's
#: attestation of their own invoice. This table drives TRD §10's margin model, the operator
#: console's pre-fill, and the picker's per-minute estimate.
#:
#: KEYED BY MODEL, and PRIVATE. The public way in is `llm_reference_inr_per_ktok(model)`,
#: which refuses an unpriced identifier with a message naming the ones it knows. A bare
#: mapping exported under the old name (`LLM_INR_PER_KTOK`, a flat `{"in", "out"}` pair) would
#: let `LLM_INR_PER_KTOK["in"]` keep parsing after the shape changed and fail at RUNTIME with
#: a `KeyError` on a metering path; the rename is what turns every stale reader into an
#: ImportError at collection time instead.
_LLM_INR_PER_KTOK: Final[Mapping[str, Mapping[str, Decimal]]] = MappingProxyType(
    {
        model: _usd_mtok_to_inr_ktok(
            input_usd=LLM_MODELS[model].price.input_usd_per_mtok,
            output_usd=LLM_MODELS[model].price.output_usd_per_mtok,
        )
        # SELECTABLE, not the whole catalogue, and the distinction is now about ROT rather
        # than about hard rule 7. It used to be the money rule itself: a REPORTED price one
        # `selectable=True` edit away from `unit_cost_paid` was the hazard, and excluding the
        # withdrawn models was the guard. That hazard is gone by construction — nothing here
        # reaches a bill. What remains is the older reason `PRICED_LLM_MODELS` was held equal
        # to the choosable set in both directions: a reference figure for a model nobody may
        # choose is a number that rots unnoticed, and a choosable model with no reference is
        # a blank cell on the console where the pre-fill should be.
        for model in SELECTABLE_LLM_MODELS
    }
)

#: The models this repository can put a rupee REFERENCE figure on, as a value.
#:
#: **IT EQUALS `SELECTABLE_LLM_MODELS` AND NO LONGER `AZURE_OPENAI_MODELS`.** That older
#: identity was true while Azure was the only leg anything was offered on, and several tests
#: and documents asserted it as if it were the invariant. It never was: the invariant is that
#: the reference card and the permitted set are the SAME SET, in both directions, so neither
#: can grow a member the other has not heard of. `agents/llm_models.every_selectable_model_
#: is_priced()` states it and `tests/llm_model_selection_test.py` fails on either direction.
PRICED_LLM_MODELS: Final[frozenset[str]] = frozenset(_LLM_INR_PER_KTOK)


def llm_reference_inr_per_ktok(model: str) -> Mapping[str, Decimal]:
    """`{"in": ₹, "out": ₹}` per 1,000 tokens for `model`, at the VENDOR'S LIST PRICE.

    ⚠ **A REFERENCE, NEVER A CHARGE.** The billing figure is `llm_inr_per_ktok` below, and
    the two are deliberately different functions with different failure modes rather than one
    function with a flag: a caller who reaches for the wrong one should get the wrong ANSWER
    loudly at the type/name level, not silently at the fourth decimal of an invoice. This one
    answers "what does the vendor list this at"; that one answers "what is this account
    actually charged".

    Refuses an unpriced identifier rather than falling back, because both fallbacks are worse
    than the error: the default's price silently under-states the dearer model, and a zero
    makes a leg look free.
    """
    try:
        return _LLM_INR_PER_KTOK[model]
    except KeyError:
        raise ValueError(
            f"{model!r} has no published reference price; this repository lists "
            f"{sorted(PRICED_LLM_MODELS)}"
        ) from None


# --- THE SARVAM CHAT LEG, WHICH IS NOT FREE ------------------------------------------
#
# ⚠ **THE FINDING: "SARVAM 105B IS FREE PER TOKEN" IS FALSE, AND THIS REPOSITORY IS BUILT
# ON IT IN THREE PLACES.** D-36 priced the Sarvam chat LLM at ₹0.00 and TRD §10 reasoned
# the margin from that zero; `calevate_shared/engine.py` (~:355) restates it, and
# `workers/script_assist.py:236` and `copilot/service.py` (~:330) go further and meter
# NOTHING for a Sarvam-served assist on the strength of it. The founder's dashboard reading
# contradicts it outright: `sarvam-105b` and `sarvam-105b-conversations` are priced per
# token, below.
#
# EVIDENCE CLASS: **VENDOR-PUBLISHED (Sarvam dashboard Model Catalogue,
# `indus.sarvam.ai/model-catalogue`, and the buy-credits pricing modal,
# `indus.sarvam.ai/pricing/buy-credits`, read by the founder on 27 Aug 2026 and relayed
# here).** Not fetched from this container — those hosts are egress-blocked here as
# `docs.sarvam.ai` is (403 on CONNECT, re-measured 27 Aug 2026).
#
# **IN RUPEES, NOT DOLLARS, WHICH IS WHY THIS IS NOT AN `LlmPriceAttestation` AND NOT AN
# `LLM_MODELS` ROW.** Three structural reasons, each of which would have to be broken to
# force it into the existing table:
#
# * Sarvam publishes and bills in INR. `LlmPrice` and `LlmPriceAttestation` are USD per
#   million tokens by construction, converted once at `PLANNING_USD_INR`; feeding this
#   card through them would mean inventing a dollar figure nobody ever read and then
#   converting it back, so the rupee a client is reasoned about would move with an fx rate
#   that has nothing to do with the invoice.
# * `LLM_MODELS` is the set a CLIENT may pick for the IN-CALL leg. Sarvam is not on offer
#   there (`SELECTABLE_LLM_MODELS` is the five in `agents/llm_models.py`); it is the
#   disclosed dashboard fallback (D-127 G-7) and the post-call extraction pass. A seat in
#   that catalogue would say something false about what the product offers.
# * It carries a CACHED-INPUT rung, which `LlmPrice`'s two-legged `{in, out}` shape has no
#   slot for at all.
#
# **NO PATH TO `unit_cost_paid`, EXACTLY AS THE CATALOGUE CARD HAS NONE** (hard rule 7).
# `llm_inr_per_ktok` is the one door to a bill and it does not read this constant — it
# raises for `sarvam-105b`, today with "not a model this repository knows", because the
# identifier has no `LLM_MODELS` entry. What that means in practice is worth stating
# plainly rather than leaving to be discovered: a Sarvam-served assist currently records NO
# cost row at all, which is a FABRICATED ZERO on an append-only ledger — the same defect
# `_sum_usage` and `usage_from_body` argue against in the other direction. Closing it is a
# change at the metering call sites, not here.
#
# ⚠ **AN OPEN GAP THIS CARD DOES NOT RESOLVE, flagged by the founder and carried rather
# than guessed: `sarvam-105b` is described as "always-on reasoning", and the pricing modal
# shows Input / Cached input / Output with NO separate reasoning-token line.** Whether
# hidden reasoning tokens are billed at the Output rate is not stated anywhere they could
# find. If they are, the effective cost of this leg is HIGHER than this card says, and on a
# short answer it could be higher by a multiple. Do not assume either way — an invoice line
# against a request of known token counts settles it.
#
# ⚠ **CAPACITY IS PER ACCOUNT, NOT PER KEY.** The Starter tier allows 40 requests/minute on
# `sarvam-105b` chat, and the limit pools across every key on the account — issuing a
# second key buys no capacity. Same reading, same date. Nothing here rate-limits anything;
# it is recorded because "free per token" tends to be read as "unmetered", and the binding
# constraint on this leg was always the request rate rather than the price.

#: Sarvam's published `sarvam-105b` chat price, in **INR per MILLION tokens**, the vendor's
#: own unit and its own currency. `cached_in` is the discounted rung for input the vendor
#: served from its own prompt cache; it is on the card and is priced here so that a future
#: meter reading `prompt_tokens_details` has a rate to use rather than a reason to invent
#: one. NUMERIC, never float (hard rule 7).
SARVAM_LLM_INR_PER_MTOK: Final[Mapping[str, Decimal]] = MappingProxyType(
    {
        "in": Decimal("29.28"),
        "cached_in": Decimal("10.98"),
        "out": Decimal("73.20"),
    }
)

#: The one identifier this card prices. `sarvam-105b-conversations` is listed by the vendor
#: at the same three figures, so it is deliberately NOT a second entry: one price, one home
#: (`calevate_shared.engine.SARVAM_DEFAULT_LLM` is the identifier the code sends).
SARVAM_PRICED_LLM: Final = "sarvam-105b"


def sarvam_llm_reference_inr_per_ktok() -> Mapping[str, Decimal]:
    """`{"in", "cached_in", "out"}` in ₹ per 1,000 tokens — a REFERENCE, never a charge.

    Per THOUSAND for the reason `billing/models.py` gives for `ktok`: that is the unit
    `usage_events` counts an LLM leg in, so a meter built on this figure multiplies rather
    than divides. Quantized at `MONEY_Q` for `_usd_mtok_to_inr_ktok`'s reason — a price the
    ledger cannot store is a price it cannot honour — which is why this is a function
    rather than a second mapping literal: one conversion, stated once.

    It is NOT `llm_inr_per_ktok` and must not be mistaken for it: that function is the one
    door to `unit_cost_paid` and reads an operator attestation or a verified catalogue
    figure. This one answers only "what does Sarvam's dashboard list this at".
    """
    return MappingProxyType(
        {
            leg: (inr_per_mtok / Decimal("1000")).quantize(MONEY_Q, rounding=ROUNDING)
            for leg, inr_per_mtok in SARVAM_LLM_INR_PER_MTOK.items()
        }
    )


#: Where the reference card above was last read. The public page now carries the same three
#: figures the founder read off the dashboard on 27 Aug 2026.
SARVAM_LLM_PRICE_SOURCE: Final = "https://www.sarvam.ai/api-pricing"
SARVAM_LLM_PRICE_READ_ON: Final = date(2026, 10, 10)

#: Platform LLMs billed in RUPEES, whose billing price is an `InrLlmPriceAttestation`
#: (`platform_inr_llm_prices`) rather than an `LlmPriceAttestation` in dollars.
INR_PRICED_LLMS: Final[frozenset[str]] = frozenset({SARVAM_PRICED_LLM})


#: Identifiers the vendor bills at another one's price: `sarvam-105b-conversations`, the
#: model that stands in on a call (see `SARVAM_PRICED_LLM`).
_BILLED_AS: Final[Mapping[str, str]] = MappingProxyType(
    {"sarvam-105b-conversations": SARVAM_PRICED_LLM}
)


def billed_llm_name(model: str) -> str:
    """The identifier `model`'s price is attested under."""
    return _BILLED_AS.get(model, model)


@dataclass(frozen=True, slots=True)
class InrLlmPriceAttestation:
    """An operator's reading of a rupee-billed LLM's price, per MILLION tokens.

    The rupee twin of `LlmPriceAttestation`: the vendor publishes and invoices in INR, so
    the attested figure is kept in INR and never passes through an exchange rate.
    `cached_in_inr_per_mtok` is None for a vendor with no cached-input rung.
    """

    model: str
    in_inr_per_mtok: Decimal
    cached_in_inr_per_mtok: Decimal | None
    out_inr_per_mtok: Decimal
    attested_by: str
    source: str


InrLlmPriceAttestationReader = Callable[[], Mapping[str, InrLlmPriceAttestation]]

_inr_attestation_reader: InrLlmPriceAttestationReader | None = None


def install_inr_llm_price_attestations(reader: InrLlmPriceAttestationReader | None) -> None:
    """Register where rupee LLM attestations come from (`install_llm_price_attestations`'
    shape and reasons). `None` uninstalls."""
    global _inr_attestation_reader
    _inr_attestation_reader = reader


def attested_inr_llm_prices() -> Mapping[str, InrLlmPriceAttestation]:
    """Every rupee LLM attestation on file. Empty when nothing is installed."""
    if _inr_attestation_reader is None:
        return MappingProxyType({})
    return _inr_attestation_reader()


def _inr_mtok_to_ktok(inr_per_mtok: Decimal) -> Decimal:
    return (inr_per_mtok / Decimal("1000")).quantize(MONEY_Q, rounding=ROUNDING)


def inr_llm_inr_per_ktok(model: str) -> Mapping[str, Decimal] | None:
    """`{"in", "cached_in", "out"}` ₹ per 1,000 tokens AS BILLED, or None when unattested.

    THE ONE DOOR from a rupee-billed LLM to `unit_cost_paid` (hard rule 7), and it opens on
    an operator attestation only — `SARVAM_LLM_INR_PER_MTOK` is a reference and has no path
    here. None rather than a raise because the callers (a standby answer, a post-call
    extraction) have already been served and must record "unpriced", not fail.
    """
    attested = attested_inr_llm_prices().get(model)
    if attested is None:
        return None
    cached = attested.cached_in_inr_per_mtok or attested.in_inr_per_mtok
    return MappingProxyType(
        {
            "in": _inr_mtok_to_ktok(attested.in_inr_per_mtok),
            "cached_in": _inr_mtok_to_ktok(cached),
            "out": _inr_mtok_to_ktok(attested.out_inr_per_mtok),
        }
    )


# --- THE OPERATOR-ATTESTED BILLING PRICE ---------------------------------------------
#
# **WHY A BILL IS PRICED FROM AN ATTESTATION AND NOT FROM A PAGE.** This product now runs on
# three vendors, and the founder holds all three accounts and installs all three keys. The
# only figure that is TRUE for this subscription is the one on this subscription's invoice:
# Azure's mandated Regional Standard deployment is vendor-confirmed at +10% over the Global
# list price the reference card carries, Google's 3.6/3.7 Flash carry a dated 2x step on
# 1 Jan 2027, and negotiated rates, committed-use discounts and promotional tiers appear on
# no published page at all. So the authoritative number is a FIRST-PARTY reading of a real
# invoice, and hard rule 7 is satisfied by it in a way no page-scrape could satisfy it.
#
# **THIS IS HARD RULE 7 MADE STRUCTURAL RATHER THAN REMEMBERED.** It used to be enforced by
# `LlmModelSpec` refusing to let a model be `selectable` on an unverified price — correct,
# but it protected `unit_cost_paid` by DELETING the model, so the whole multi-vendor offering
# was blocked by an egress rule. The protection now sits at the seam it is actually about:
# a catalogue price has no path to a bill at all, and `llm_inr_per_ktok` below is the one
# door, with exactly two keys.
#
# **THE STORAGE AND THE CONSOLE SCREENS ARE NOT HERE, DELIBERATELY.** `apps/api/ops/` owns
# where an attestation is kept, who may write one and what the form looks like; this module
# owns the CONTRACT — the record, the reader, and what happens when there is nothing to read.
# `install_llm_price_attestations` is the whole seam between them, and it is a function
# rather than an import so that the money module never depends on the console module.


@dataclass(frozen=True, slots=True)
class LlmPriceAttestation:
    """What an operator read off their own vendor invoice or console, for ONE model.

    **EVERY FIELD EXCEPT THE TWO PRICES IS PROVENANCE, AND THAT IS THE POINT.** A number in a
    settings row is indistinguishable from a number somebody guessed six months ago; this
    record cannot be written without saying who read it, when, and off what. `read_on` is what
    makes an attestation STALE rather than merely old — vendor prices move, and a figure
    nobody has re-read in a year is a claim about last year's invoice.

    USD PER MILLION TOKENS, the vendor's own unit, for `LlmPrice`'s reason: the rupee
    conversion happens once, at a named exchange rate, in `_usd_mtok_to_inr_ktok`. An
    operator typing rupees would be typing a number that already folded in an fx rate nobody
    recorded, and it could never be re-derived when the rate moved.

    `Decimal`, never `float` (hard rule 7). The ops layer parses the operator's input through
    `Decimal(str(...))` or a pydantic `condecimal` — never through a JSON float, which cannot
    hold `0.165` exactly and would put a rounding error four decimals deep into every minute.
    """

    model: str
    input_usd_per_mtok: Decimal
    #: USD per MILLION output tokens, or **`None` for a model that has no output charge**.
    #:
    #: `None` MEANS "THE VENDOR BILLS NO OUTPUT LEG", NEVER "NOBODY ENTERED IT" (D-608). The
    #: state arrived with the EMBEDDING models: an embedding request returns a vector, the
    #: vendor's `usage` block carries no output half, and every metering site already records
    #: `tokens_out=0` as the truth about it rather than as a default. The alternatives were
    #: both worse — asking the operator for a figure that does not exist invites a guess onto
    #: an append-only ledger, and storing a zero would trip the `> 0` guard below, which
    #: exists so that a model priced at nothing cannot look like a working leg.
    #:
    #: `llm_inr_per_ktok` renders it as an exact `0` rupee rate, which is arithmetically the
    #: same thing on a row whose quantity is always zero and is honest on the one that is not.
    output_usd_per_mtok: Decimal | None
    #: When the operator read it. Not when the row was written — an operator correcting a
    #: typo is not a fresh reading, and only the reading's own date can say so.
    read_on: date
    #: Who read it, in whatever form the console records an operator (an id or an email).
    #: Free-form because this module must not know the shape of an operator identity.
    attested_by: str
    #: Where — an invoice number, a console URL, a billing-export line. Free-form for the
    #: same reason, and REQUIRED for D-31/D-32's: an unattributed figure is the defect class.
    source: str
    #: USD per MILLION input tokens the vendor served from its prompt cache, or `None` when
    #: the operator attested no cached rung — input is then priced at `input_usd_per_mtok`
    #: whatever the provider reports, exactly as before the rung existed (D-816).
    cached_input_usd_per_mtok: Decimal | None = None

    def __post_init__(self) -> None:
        # `is not None and <= 0` rather than `<= 0`, and the distinction is the whole of
        # D-608's money change: an ABSENT output leg is a fact about the vendor, a ZERO one
        # is a figure somebody typed. The first is accepted and rendered as ₹0; the second
        # is refused here exactly as it always was.
        if self.input_usd_per_mtok <= 0 or (
            self.output_usd_per_mtok is not None and self.output_usd_per_mtok <= 0
        ):
            raise ValueError(
                f"{self.model!r} was attested at a non-positive price "
                f"({self.input_usd_per_mtok}/{self.output_usd_per_mtok}). A zero here bills "
                "every minute on this model at ₹0 and looks exactly like a working leg — "
                "which is the one metering failure nobody investigates."
            )
        cached = self.cached_input_usd_per_mtok
        if cached is not None and not Decimal("0") < cached <= self.input_usd_per_mtok:
            raise ValueError(
                f"{self.model!r} was attested with a cached-input price of {cached}, which "
                f"is not above zero and at most the input price ({self.input_usd_per_mtok}). "
                "A cache hit is a discount on input, never free and never dearer."
            )
        if not self.attested_by.strip() or not self.source.strip():
            raise ValueError(
                f"{self.model!r} was attested with no reader or no source. An attestation is "
                "stronger evidence than a vendor's page ONLY because somebody named is "
                "answering for it; without that it is a number in a text box."
            )


#: A function returning every attestation on file, keyed by model. Installed by the ops layer.
LlmPriceAttestationReader = Callable[[], Mapping[str, LlmPriceAttestation]]

_attestation_reader: LlmPriceAttestationReader | None = None


def install_llm_price_attestations(reader: LlmPriceAttestationReader | None) -> None:
    """Register where attested prices come from. `None` uninstalls (what tests reset to).

    **A REGISTRATION RATHER THAN AN IMPORT, AND THE DIRECTION IS THE WHOLE REASON.** The
    money module may not import the console module: `apps/api/ops/` already reads
    `billing/`, and the reverse edge would be an import cycle and, worse, a rate card that
    could not be exercised without a database. So the console calls this once at startup and
    `billing/` stays a pure function of its inputs.

    ⚠ **PROCESS-WIDE MUTABLE STATE, WHICH THIS REPOSITORY OTHERWISE AVOIDS.** The rejected
    alternative was threading a `Mapping` through every caller of `llm_inr_per_ktok` — the
    metering path, the assist meter, the picker and two guards — which is where "one way per
    problem" would normally point. It was rejected because those callers are several layers
    deep in code that has no business knowing prices exist, and passing a price table through
    them would put the money seam in five signatures instead of one. `get_settings()` and
    `platform_config.snapshot()` are the same shape for the same reason, so this follows the
    pattern already in the tree rather than inventing a sixth one.
    """
    global _attestation_reader
    _attestation_reader = reader


def attested_llm_prices() -> Mapping[str, LlmPriceAttestation]:
    """Every attestation on file. EMPTY when nothing is installed, never an error.

    Empty is the correct state for CI, for a fresh deployment and for every unit test, and it
    is not a failure — it means the Azure leg bills off its verified catalogue reading exactly
    as it did before this seam existed, and the other two legs are simply not offerable yet.
    """
    if _attestation_reader is None:
        return MappingProxyType({})
    return _attestation_reader()


def llm_price_is_billable(model: str) -> bool:
    """May a rupee figure for `model` reach `unit_cost_paid`? **THIS IS HARD RULE 7.**

    True on exactly two grounds, and there is no third:

    1. **An operator attested it** — a first-party reading of this account's own invoice.
    2. **The catalogue price was READ FROM THE VENDOR** (`price.evidence.verified`) — the
       incumbent Azure figures, which is why the Azure leg bills today with nothing installed
       and why this change moves no existing behaviour.

    A REPORTED figure — a tracker, a search summary, a vendor page nobody in this repository
    can re-fetch — is never billable, and no edit to `LLM_MODELS` can make it so. That is the
    property the old import-time raise protected by deleting the model; it is protected here
    by refusing the money instead, which leaves the model free to be offered the moment its
    price is attested.

    Total and never raising, including on an identifier the catalogue has forgotten: a model
    read back off a historical `usage_events` row is not billable and the honest answer is
    False, not an exception on a statement-rendering path.
    """
    if model in attested_llm_prices():
        return True
    if model in attested_inr_llm_prices():
        return True
    spec = LLM_MODELS.get(model)
    if spec is not None:
        return spec.price.evidence.verified
    # THE ENCODER CATALOGUE IS ASKED SECOND AND UNDER THE SAME TWO GROUNDS (D-608), never
    # under a looser one. `EMBEDDING_MODELS` carries a one-legged price whose evidence is
    # `verified=False` today — OpenAI's price page was never read here — so this arm returns
    # False for every encoder until an operator attests, which is why the dashboard's vector
    # arm is off on a fresh deployment and says so in one log line rather than embedding for
    # free.
    embedding = EMBEDDING_MODELS.get(model)
    return embedding is not None and embedding.price.evidence.verified


def llm_inr_per_ktok(model: str) -> Mapping[str, Decimal]:
    """`{"in": ₹, "out": ₹}` per 1,000 tokens **AS BILLED**. NO DEFAULT AND NO FALLBACK.

    THE ARGUMENT IS THE POINT (D-410). Which model a call ran is a per-agent choice now, so
    the only correct price is the one for the model the caller actually used — and the caller
    is the only one who knows it. Every reachable call site therefore names it.

    **THE ATTESTATION WINS WHEREVER THERE IS ONE, INCLUDING OVER A VERIFIED AZURE FIGURE**,
    and that ordering is deliberate rather than incidental. The catalogue's Azure prices are a
    Global Standard LIST reading; we are mandated onto REGIONAL Standard, which the vendor's
    own East US 2 card puts at +10%. So an operator who has entered what their invoice says is
    holding a strictly better number than the one in source, and a rate card that preferred
    its own constant would be preferring a figure it can prove is low.

    **AND IT RAISES RATHER THAN RETURNING ZERO FOR A MODEL NOBODY PRICED**, which is the
    behaviour hard rule 7 actually needs. An unpriced minute is not a free minute, it is an
    UNMETERED one: a leg quietly returning ₹0 looks like a working deployment, produces
    `usage_events` rows that reconcile against nothing, and is discovered when somebody
    compares a vendor invoice to a month of ledger. `offerable_models()` is what stops a
    client ever reaching this arm — a model with no billable price is not offered, is refused
    by `validate_llm_model` and is refused again at publish — so this raise is for the way in
    that no picker guards: an identifier read back off a historical row, or an operator
    revoking an attestation under accounts that already chose.
    """
    attested = attested_llm_prices().get(model)
    if attested is not None:
        return _usd_mtok_to_inr_ktok(
            input_usd=attested.input_usd_per_mtok, output_usd=attested.output_usd_per_mtok
        )
    inr = inr_llm_inr_per_ktok(model)
    if inr is not None:
        return MappingProxyType({"in": inr["in"], "out": inr["out"]})
    if model in INR_PRICED_LLMS:
        raise ValueError(
            f"{model!r} is billed in rupees and no operator has attested its price. The "
            "reference card (SARVAM_LLM_INR_PER_MTOK) has no path to unit_cost_paid; enter "
            "the invoice figure in the ops console (POST /v1/ops/inr-llm-prices/{model})."
        )
    spec = LLM_MODELS.get(model)
    if spec is not None and spec.price.evidence.verified:
        return _usd_mtok_to_inr_ktok(
            input_usd=spec.price.input_usd_per_mtok, output_usd=spec.price.output_usd_per_mtok
        )
    embedding = EMBEDDING_MODELS.get(model)
    if embedding is not None:
        # The SAME two grounds, one catalogue further along (D-608). `output_usd=None` is the
        # vendor's own shape and not a missing figure — see `LlmPriceAttestation`.
        if embedding.price.evidence.verified:
            return _usd_mtok_to_inr_ktok(
                input_usd=embedding.price.input_usd_per_mtok, output_usd=None
            )
        raise ValueError(
            f"{model!r} is an embedding model with no billable price. Its catalogue figure "
            f"({embedding.price.evidence.source}) is not a vendor reading this repository "
            "can stand behind, and no operator has attested one. Enter the price from the "
            "vendor invoice in the ops console (model pricing -> embedding models); until "
            f"then {embedding.used_for} stays off and nothing is charged for it."
        )
    if spec is None:
        raise ValueError(
            f"{model!r} is not a model this repository knows, so nothing can price it. "
            f"Known: {sorted(LLM_MODELS)}, embeddings {sorted(EMBEDDING_MODELS)}."
        )
    raise ValueError(
        f"{model!r} has no billable price. Its catalogue figure "
        f"({spec.price.evidence.source}) is not a vendor reading this repository can stand "
        "behind, and no operator has attested one. Charging a client from it would put "
        "unverified evidence into unit_cost_paid (hard rule 7). Enter the price from the "
        "vendor invoice in the ops console; until then this model is not offerable."
    )


#: Tokens in one unit of the cached-input ledger row (`ai_assist_10ktok_cached_in`).
#:
#: TEN THOUSAND rather than the thousand every other LLM unit counts in, because a cache hit
#: is priced an order of magnitude below input and `unit_cost_paid` keeps four decimals.
#: Gemini 3.1 Flash-Lite caches at $0.025 per 1M input tokens (ai.google.dev/gemini-api/docs/
#: pricing, read 18 Oct 2026): ₹0.002375 per thousand at `PLANNING_USD_INR`, which stores as
#: 0.0024 — 1.05%, over `LEDGER_RATE_ERROR_BUDGET` — and ₹0.02375 per ten thousand, which
#: stores within 0.2%. A token count over ten thousand is still exact at four decimals.
CACHED_TOKENS_PER_UNIT: Final[Decimal] = Decimal("10000")


def cached_input_rate_exact(model: str) -> Decimal | None:
    """The attested cached-input price for `model` in ₹ per `CACHED_TOKENS_PER_UNIT` tokens,
    UNQUANTIZED, or None when no operator attested a cached rung for it.

    The same two attestation stores `llm_inr_per_ktok` reads and nothing else: a cached
    figure reaches `unit_cost_paid` only as a first-party reading (hard rule 7). A catalogue
    model with a verified list price but no attested cached rung answers None, so its input
    is priced at the full rate whatever the provider reports — what it cost before D-816.
    """
    attested = attested_llm_prices().get(model)
    if attested is not None:
        if attested.cached_input_usd_per_mtok is None:
            return None
        per_mtok_inr = attested.cached_input_usd_per_mtok * PLANNING_USD_INR
        return per_mtok_inr * CACHED_TOKENS_PER_UNIT / Decimal("1000000")
    inr = attested_inr_llm_prices().get(model)
    if inr is None or inr.cached_in_inr_per_mtok is None:
        return None
    return inr.cached_in_inr_per_mtok * CACHED_TOKENS_PER_UNIT / Decimal("1000000")


def cached_input_inr_per_unit(model: str) -> Decimal | None:
    """`cached_input_rate_exact` at the ledger's quantum — what a cached-input row stores."""
    rate = cached_input_rate_exact(model)
    return None if rate is None else rate.quantize(MONEY_Q, rounding=ROUNDING)


#: THE REFERENCE CONVERSATION the §10 per-minute figure is computed from. Every number
#: here is an ASSUMPTION and is named so it can be argued with, which is the whole reason
#: the per-minute figure is a function rather than a literal: the old "₹0.15-0.20/min for
#: a paid LLM" in TRD §10 had no inputs at all, so nobody could tell whether it had gone
#: stale when the model, the price or the prompt changed. All three have, twice.
#:
#: `prompt_tokens` — the system prompt as `compose_engine_prompt` renders it: a client's
#: script, the opening line, `TRUTHFUL_ANSWER_DIRECTIVE`, and whatever RAG snippet the
#: turn carried.
#:
#: `turn_tokens` — one full exchange, caller utterance plus agent reply, at Telugu's
#: token fertility (~2.1-2.3 tokens per word against English's ~1.2-1.4).
#:
#: `turns_per_minute` — six, a ten-second turn cycle on a phone call.
#:
#: `output_tokens_per_turn` — well under the 400-token cap, which is a safety valve
#: rather than a target.
#:
#: MODEL-INDEPENDENT ON PURPOSE: the conversation is the conversation whichever model
#: answers it, so switching models moves the PRICE and not the shape. That is what makes
#: the two published curves comparable at all.
REFERENCE_CALL: Final[Mapping[str, int]] = MappingProxyType(
    {
        "prompt_tokens": 900,
        "turn_tokens": 60,
        "turns_per_minute": 6,
        "output_tokens_per_turn": 35,
    }
)


def llm_cost_inr_per_minute(minutes: int, *, model: str) -> Decimal:
    """What the in-call LLM leg costs per minute on a call of this length, at list price.

    **IT IS NOT A CONSTANT PER MINUTE, AND THAT IS THE FINDING.** TRD §6.1 records that
    the full conversation is resent to the model on every turn, so input tokens grow
    linearly through a call and total input cost grows QUADRATICALLY with duration. A
    single "₹x/min" figure is therefore a blended average that a long call skews above.
    Taking `minutes` as an argument is what stops the
    cost model quoting minute one and reasoning about minute ten.

    **THE ONE LEVER THAT WOULD BEND THIS CURVE IS PROMPT CACHING, AND WHETHER THE ENGINE
    EXPOSES IT IS UNKNOWN — NOT IN THE MIRROR (OPERATIONS §2 gate 42).** The system prompt
    is byte-identical every turn (`compose_engine_prompt`), so a provider that cached the
    resent prefix would bill it at a cache-hit rate — but the Bolna docs mirror documents
    prompt caching for DeepSeek ONLY (`bolna-findings/mirror/pages/providers/llm-model/
    deepseek.md:59-61`), not for our azure-openai / openai / google legs, and exposes no
    cache field on the agent config. This function therefore prices the FULL resend, with
    NO cache discount assumed: a saving nobody has cited may not be folded into the margin
    model (hard rule 11). Gate 42 closes it with a primary source and a `cached_tokens`
    reading on a real call; until then this curve is the honest one.

    **AND `model` IS KEYWORD-ONLY AND HAS NO DEFAULT** for the reason the section comment
    gives: the two selectable models differ by 2.7x, the switch between them is live, and
    a default here would make every caller's silence read as a claim about which one is
    deployed. Callers that quote a figure must say which model it is a figure FOR — TRD
    §10.1 publishes one row per model, and `scripts/check_docs_drift.py` scores each row
    against this function called with that row's own model.

    ⚠ **THIS IS WHAT THE LEG COSTS *US*. IT IS NOT A CLIENT-FACING PRICE AND MUST NEVER BE
    PUBLISHED AS ONE.** Written here rather than left to the section comment above because
    the distinction has already been lost once in this repository, on a bigger number:
    `charge_for_call` debited a prepaid wallet with `cost.total_inr` — the ENGINE's charge
    to us — while the client's own screen priced the same minute at `self_serve_inr_per_min`
    (P1.1/P1.3, argued in full at `prepaid_billed_inr`). One variable cannot answer both
    "what did we pay" and "what does the client owe", and this function answers the first.

    WHAT A CLIENT ACTUALLY PAYS FOR A MINUTE is `prepaid_billed_inr` on the prepaid motion
    and `billing.service.priced_overage` on the managed one, PLUS the model surcharge their
    plan quotes (`plans.llm_model_surcharge`, D-455). **None of the three takes a model,
    and that is still the whole point**: minutes are billed at the plan's rate, and the
    upgrade is billed at the plan's SURCHARGE — a rate a founder set, never a figure
    derived from this function.

    **THIS PARAGRAPH USED TO END "and moves their bill by exactly zero", WHICH WAS TRUE AND
    WAS THE DEFECT.** D-454 gave clients the choice and nothing priced it, so a client
    moving onto a model that costs us 2.7x paid nothing more. D-455 is the repricing;
    what has NOT changed is that this figure is still ours and is still not the client's
    price. A screen that prints it beside the words "what you pay" is wrong twice — it
    states a number nobody is charged, and it publishes our supplier cost and hence our
    margin to the client it is a margin on. The client-facing figure is
    `client_surcharge_inr_per_minute` (`agents/llm_routes.py`), and this one appears only
    on the operator's console; `tests/llm_cost_model_test.py` pins that no function
    deciding a client's bill can be told which model ran, so the two cannot be quietly
    reconciled the wrong way round.

    **IT PRICES FROM THE CATALOGUE REFERENCE, NOT FROM THE ATTESTED FIGURE**, and that is
    the one thing to know before reusing it. Its readers are TRD §10.1's published per-model
    rows, `scripts/check_docs_drift.py` (which recomputes each row and fails on drift) and the
    pilot scorecard — all of them statements about the MARGIN MODEL, which must be the same
    number on a laptop, in CI and on a founder's screen. An attested figure is per-deployment
    and absent in CI, so pricing this from it would make a documentation gate unrunnable
    anywhere the console had not been filled in, and would make TRD's published economics
    move when an operator typed. What a minute actually COSTS this account is
    `llm_inr_per_ktok`, and the gap between the two is the known +10% Regional Standard
    premium named at `_LLM_INR_PER_KTOK`.

    Rounded ONCE, at the end. Quantizing per turn would round 6·N times and drift.
    """
    return _reference_call_inr_per_minute(
        minutes,
        price=llm_reference_inr_per_ktok(model),
        prompt_tokens=REFERENCE_CALL["prompt_tokens"],
    )


def own_model_reference_inr_per_ktok(model: str) -> Mapping[str, Decimal]:
    """`llm_reference_inr_per_ktok` for a model ThinnestAI calls may run on our key (D-817).

    That leg also runs `own_model_call` models no client may choose, which the reference card
    leaves out because it is held equal to the choosable set (`PRICED_LLM_MODELS`); their
    figure is derived here from the same catalogue list price by the same conversion. A
    margin guard, never a charge: what a call costs is metered at `llm_inr_per_ktok`.
    """
    spec = LLM_MODELS.get(model)
    if spec is None or not spec.own_model_call:
        return llm_reference_inr_per_ktok(model)
    return _usd_mtok_to_inr_ktok(
        input_usd=spec.price.input_usd_per_mtok, output_usd=spec.price.output_usd_per_mtok
    )


def _reference_call_inr_per_minute(
    minutes: int, *, price: Mapping[str, Decimal], prompt_tokens: int
) -> Decimal:
    """`REFERENCE_CALL` priced with `prompt_tokens` in place of its own prompt: the one
    arithmetic behind TRD §10.1's rows (at the reference prompt) and the own-model floor (at
    our real prompt size, `own_model_floor_inr_per_min`)."""
    if minutes < 1:
        raise ValueError("a reference call is at least one minute")
    if prompt_tokens < 0:
        raise ValueError("a prompt cannot have fewer than zero tokens")
    turns = minutes * REFERENCE_CALL["turns_per_minute"]
    # Turn k carries the prompt plus everything said before it (k-1 exchanges), so the
    # sum over the call is `turns * prompt + turn_tokens * (0 + 1 + … + turns-1)`.
    input_tokens = prompt_tokens * turns + REFERENCE_CALL["turn_tokens"] * (
        turns * (turns - 1) // 2
    )
    output_tokens = REFERENCE_CALL["output_tokens_per_turn"] * turns
    total = (Decimal(input_tokens) * price["in"] + Decimal(output_tokens) * price["out"]) / Decimal(
        "1000"
    )
    return (total / Decimal(minutes)).quantize(MONEY_Q, rounding=ROUNDING)


def value_rung_tts_inr_per_char() -> Decimal:
    """The VALUE RUNG's cost-model rate per character. Exact, unquantized: ₹30/10,000 is
    ₹0.003 and dividing is where precision is lost if it is done twice. Callers multiply by
    a character count and quantize once.

    **IT MODELS MARGIN AND REACHES NO BILL**, which is the whole reason it may exist at all
    while no TTS minute is billed — see `TTS_INR_PER_10K_CHARS` for what the scalar
    now means and why it was frozen rather than deleted. Its two callers are
    `tts_inr_per_call_minute` (the floor, TRD §10.1's per-call-minute cell, the measured
    speaking-rate board) and nothing else. **Do not wire it to `unit_cost_paid`.**

    No provider argument, on purpose: this is ONE rung's frozen scalar, not a per-vendor
    card. The premium rung has its own arithmetic (`cartesia_cost_inr_per_call_minute`,
    a subscription priced per minute only at a named volume), and a `provider` argument here
    would invite a caller to meter a Cartesia character as if this scalar applied to it.
    """
    return TTS_INR_PER_10K_CHARS / _CHARS_UNIT


def tts_inr_per_call_minute(chars_per_call_minute: Decimal) -> Decimal:
    """What one minute of CALL costs on the TTS leg at a given speaking rate.

    TRD §10.1's per-call-minute cell — ₹1.08-1.62 — is exactly this function over
    `TTS_ASSUMED_CHARS_PER_CALL_MINUTE`, and the measured board
    (`billing/tts_speaking_rate.py`) is the same function over what the transcripts say.
    One function for both so the assumed and the measured figures can never be priced by
    two arithmetics; multiply once, quantize once (`value_rung_tts_inr_per_char`'s
    contract). **THIS IS THE COST MODEL, NOT A BILL.**

    A speaking rate is a Decimal and never a float: it is chars x 60 / seconds computed
    exactly upstream, and a float here would put the one rounding this module exists to
    avoid on the largest single leg of the cost model.
    """
    if chars_per_call_minute < 0:
        raise ValueError("a speaking rate cannot be negative")
    return (value_rung_tts_inr_per_char() * chars_per_call_minute).quantize(
        MONEY_Q, rounding=ROUNDING
    )


def stt_rate_inr_per_minute() -> Decimal:
    """The Saaras rate per minute of audio: the ledger rate for `stt_min` rows, and TRD
    §10.1's ₹0.50/min cell, DERIVED from `STT_INR_PER_HOUR` and never restated.

    **PER MINUTE AND NOT PER SECOND, because this figure lands in `unit_cost_paid`**
    (`billing/ai_quota`'s `ai_stt_min` rows). ₹30/hour is ₹0.008333… a second, which
    NUMERIC(12,4)
    stores as 0.0083 — 0.4% light on every STT second of every call. Per minute it is
    ₹0.5000 exactly (`billing/models.py` at `stt_min`, D-638).

    Unquantized: the column's INSERT is the one rounding, and handing back a rounded figure
    here would make this a second rounding site. `scripts/check_docs_drift.py` §4d diffs
    the doc's per-minute cell against this function.
    """
    return STT_INR_PER_HOUR / _MINUTES_PER_HOUR


#: Seconds in a minute, exact, for the client billing increment below.
_SECONDS_PER_MINUTE: Final[Decimal] = _SECONDS_PER_HOUR / _MINUTES_PER_HOUR

# --- THE TWO COST FLOORS, one per voice tier (D-547) ------------------------------------
#
# Each floor is the WORST-CASE cost of one call-minute on that voice, SUMMED FROM THE
# NAMED LEGS ABOVE rather than typed as one blended figure. The blend this replaced
# (₹3.70, "TRD §10.3's launch band taken at a founder-approved point") could not say
# which leg had moved when a vendor price did, and it carried a telephony leg that is not
# ours to carry. The sum re-scores itself when any leg constant moves, which is what a
# margin guard is for.
#
# **NO TELEPHONY LEG IN THESE TWO BASE FLOORS (D-474, Model B).** They are the speech and
# model legs priced as if we ran them; ThinnestAI's floors replace both outright
# (`cost_floor_inr_per_min(voice, engine=...)`, below).
#
# THE LEGS, with the evidence class of each (hard rule 11):
#
#   engine compute       ₹0.95  VERIFIED-VENDOR-DOCS — a published "$0.01/min active" for
#                               the container that runs one conversation, recorded with
#                               its citation at `docs/evidence/
#                               engine-replacement-comet-2026-09-06.md:93,103,122` (the
#                               vendor page shows NO date), at `PLANNING_USD_INR` (₹95/$, D-768).
#                               ⚠ **RESERVED CAPACITY IS NOT IN THIS ROW AND MUST NOT
#                               BE.** The same page prices a warm instance at
#                               $0.0005/min whether or not a call is on it —
#                               $21.60/instance/month, ₹2,052 at ₹95 — which is a FIXED
#                               cost of standing up the platform, like the VPS, not a
#                               cost of the marginal minute. Folding it in would require
#                               a utilisation assumption (₹/min = 0.95 + 2052/minutes),
#                               and an unmeasured assumption baked into a floor is how a
#                               floor stops meaning anything. It is carried as
#                               `ENGINE_RESERVED_INSTANCE_USD_PER_MIN` below, priced in
#                               the runway rather than the per-minute floor.
#                               ⚠ Billing GRANULARITY is **UNKNOWN** — the page states no
#                               rounding unit for an active minute, so per-minute is what
#                               the model assumes.
#   STT                  ₹0.50  VENDOR-PUBLISHED — `STT_INR_PER_HOUR` / 60, per the Sarvam
#                               catalogue reading recorded on that constant.
#   LLM                  ₹0.24  ESTIMATE over a VENDOR-PUBLISHED list price — the
#                               `REFERENCE_CALL` shape priced at TRD §10.1's LONGEST
#                               published point (10 min) on the base-rate model. Longest
#                               because the curve is quadratic in call length
#                               (`llm_cost_inr_per_minute`), so 10 min is the worst of the
#                               three the doc publishes; the model is the one the plan
#                               rate is frozen against (`BASE_RATE_LLM_MODEL` below is
#                               this same constant — `tests/cost_floor_test.py` pins it).
#   TTS                  ₹1.4580 ESTIMATE over VENDOR-PUBLISHED — `TTS_INR_PER_10K_CHARS`
#                               at the TOP of `TTS_ASSUMED_CHARS_PER_CALL_MINUTE` (540
#                               chars/min, itself unmeasured — pilot gate 12).
#   ─────────────────────────
#   Clear floor          ₹3.1491/min  (0.95 + 0.50 + 0.2411 + 1.4580)
#
# ⚠ **EVIDENCE CLASS OF THE SUM: ESTIMATE**, and it is now the SPEAKING RATE rather than the
# fee that caps it — the fee is VERIFIED-VENDOR-DOCS above, and the weakest
# input left is `TTS_ASSUMED_CHARS_PER_CALL_MINUTE`'s 360-540 band, which TRD §10.1 itself
# calls unmeasured (pilot gate 12) and which the admin spend board's "TTS speaking rate —
# measured" card exists to replace. The floor takes the TOP of that band, so a real count
# inside it makes the floor conservative and a count ABOVE it makes the floor wrong in the
# expensive direction — Indic character density is exactly the risk §10.1 names. It models
# margin and reaches no bill (`unit_cost_paid` is hard rule 7's subject; this is not it).
# A pooled measurement at twenty or more calls is what replaces the band.

#: What the engine charges for one ACTIVE call-minute, in the unit the VENDOR publishes it
#: in. $0.01/min, VERIFIED-VENDOR-DOCS — see the leg table above for the citation, for why
#: reserved capacity is deliberately not in this number, and for the granularity question
#: that is still open.
ENGINE_PLATFORM_FEE_USD_PER_MIN: Final[Decimal] = Decimal("0.01")

#: What a WARM instance costs per minute whether or not a call is on it — $0.0005/min, one
#: session per instance (same citation as the leg table's engine row). **DELIBERATELY NOT
#: SUMMED INTO ANY FLOOR**: it is a fixed cost of standing up the platform, like the VPS,
#: and converting it to ₹/min needs a utilisation figure nobody has measured. One warm slot
#: is $21.60/month (43,200 min), ₹2,052 at `PLANNING_USD_INR`. Carried here so the runway
#: and the capacity plan have one place to read it instead of re-deriving it each time.
ENGINE_RESERVED_INSTANCE_USD_PER_MIN: Final[Decimal] = Decimal("0.0005")

#: ₹0.95 — DERIVED, so a conversion change and a fee change are distinguishable. Written as
#: a rupee literal until D-547; the vendor states dollars, and restating their number in our
#: currency was a place a re-read could not land.
ENGINE_PLATFORM_FEE_INR_PER_MIN: Final[Decimal] = ENGINE_PLATFORM_FEE_USD_PER_MIN * PLANNING_USD_INR

#: The reference call length the LLM leg is priced at inside a cost floor: the longest of
#: the three points TRD §10.1 publishes (1 / 5 / 10 min), because that curve rises with
#: length and a floor takes the worst case.
COST_FLOOR_REFERENCE_CALL_MINUTES: Final = 10


def _ex_tts_cost_inr_per_min() -> Decimal:
    """The three legs both voices share — fee, STT, LLM — EXACT, before any TTS leg.

    One function for both floors so the shared legs cannot be summed two ways. Not
    quantized: each floor quantizes ONCE after adding its own TTS leg.
    """
    return (
        ENGINE_PLATFORM_FEE_INR_PER_MIN
        + stt_rate_inr_per_minute()
        + llm_cost_inr_per_minute(
            COST_FLOOR_REFERENCE_CALL_MINUTES, model=AZURE_OPENAI_DEFAULT_MODEL
        )
    )


# --- WHICH SPEAKING RATE A COST FIGURE WAS STRUCK AT (D-557) --------------------------
#
# THE HALF-WIRED SEAM THIS CLOSES. `billing/tts_speaking_rate.py` has measured the speaking
# rate from our own transcripts — and nothing consumed it. Every floor, every
# margin and every break-even in this file divided by the assumed 540 while a measurement
# sat on a board beside them. A number that is measured, displayed and then ignored by the
# arithmetic it was built to correct is the defect CLAUDE.md calls a half-wired feature;
# this type is the wire.
#
# **A BASIS TRAVELS WITH ITS FIGURE, AND THAT IS THE WHOLE TYPE.** A margin computed from a
# measurement and a margin computed from an assumption are different claims, and a screen
# that shows them identically is the class of defect D-556 was raised for one leg over. So
# nothing here takes a bare `Decimal` speaking rate: a caller passes the basis, and every
# consumer can therefore say — on the wire, not in a comment — whether the rupee it printed
# was measured, from how many calls, over which months.
#
# **NO DEFAULT ARGUMENT ANYWHERE.** `clear_cost_floor_at` requires the basis, so a consumer
# that silently reverts to the assumption has to say so in its own source. That is what
# `tests/tts_speaking_rate_loop_test.py` reverts to prove the loop cannot quietly reopen.


@dataclass(frozen=True, slots=True)
class SpeakingRateBasis:
    """A chars-per-call-minute figure and WHERE IT CAME FROM. Never one without the other.

    `measured` is not decoration: it decides how a screen may label the rupee derived from
    it, and it is refused unless the sample really cleared the bar (`__post_init__`). The
    window is the IST billing months the sample spans — present exactly when the figure is
    measured, because an assumption has no window and inventing one would make TRD §10.1's
    band look like a reading of some period.
    """

    #: Characters of agent speech per minute of CALL. Strictly positive: a zero rate would
    #: price the TTS leg at nothing, which is the flattering direction, and a fleet that
    #: has spoken no characters at all is an ABSENCE of a measurement, not a rate of zero.
    chars_per_call_minute: Decimal
    measured: bool
    #: How many calls the figure was pooled over, and the bar it had to clear. Both are
    #: published even when the figure is the assumption, because "we have 7 calls and need
    #: 20" is the sentence an operator needs and "unmeasured" is not.
    calls: int
    minimum_calls: int
    #: `"2026-07..2026-09"`, or `None` for an assumption.
    window: str | None

    def __post_init__(self) -> None:
        if self.chars_per_call_minute <= 0:
            raise ValueError("a speaking rate must be positive")
        if self.calls < 0 or self.minimum_calls < 0:
            raise ValueError("a sample size cannot be negative")
        # THE ONE RULE THAT MAKES `measured` MEAN ANYTHING. Hard rule 11 applied to our own
        # data: a figure from under the bar may be shown, and may not be CALLED a
        # measurement — so the type refuses to hold that combination at all, rather than
        # leaving each of the four consumers to remember the check.
        if self.measured and self.calls < self.minimum_calls:
            raise ValueError(
                f"{self.calls} call(s) is below the {self.minimum_calls} a published "
                "speaking rate needs; build an assumed basis instead"
            )
        if self.measured != (self.window is not None):
            raise ValueError("a measured speaking rate has a window and an assumed one does not")

    @property
    def label(self) -> str:
        """One line an operator can read under a rupee. No vendor names — this is a rate."""
        if self.measured:
            return (
                f"measured {self.chars_per_call_minute} chars/call-min "
                f"over {self.calls} calls, {self.window}"
            )
        assumed = (
            f"assumed {self.chars_per_call_minute} chars/call-min (unmeasured - pilot gate 12)"
        )
        # A bar of zero is not a sample that fell short — it is the module-level constant,
        # struck before anything had been counted. Printing "0 of 0 calls" against it reads
        # as a failed measurement rather than as the model's own assumption.
        if self.minimum_calls == 0:
            return assumed
        return f"{assumed}; {self.calls} of {self.minimum_calls} calls measured"


def assumed_speaking_rate(*, calls: int = 0, minimum_calls: int = 0) -> SpeakingRateBasis:
    """TRD §10.1's band at its TOP, plus the sample that FAILED to displace it.

    The top and not the middle, for the reason the floor takes every worst case: a chattier
    agent than assumed is the expensive direction, and Indic character density is exactly
    the risk §10.1 names. `calls`/`minimum_calls` are the sample that fell short, carried so
    a screen can say how far short rather than only "unmeasured".
    """
    return SpeakingRateBasis(
        chars_per_call_minute=TTS_ASSUMED_CHARS_PER_CALL_MINUTE[1],
        measured=False,
        calls=calls,
        minimum_calls=minimum_calls,
        window=None,
    )


#: The basis every FROZEN figure in this module is struck at, and the fallback whenever no
#: measurement has cleared the bar.
ASSUMED_SPEAKING_RATE: Final[SpeakingRateBasis] = assumed_speaking_rate()


@dataclass(frozen=True, slots=True)
class ClearCostFloor:
    """What one Clear call-minute costs at a NAMED speaking rate, and what it is judged at.

    `refusal_inr_per_min` is `SELF_SERVE_COST_FLOOR_INR_PER_MIN` — the FROZEN bound the
    write paths actually refuse below — carried beside the live figure for the reason the
    Cartesia block carries both (D-556): the two differ the moment a measurement lands, and
    an operator must be able to see which number blocks a save.
    """

    inr_per_min: Decimal
    basis: SpeakingRateBasis
    refusal_inr_per_min: Decimal

    @property
    def above_refusal(self) -> bool:
        """The dangerous direction, named. True when the fleet really speaks MORE than the
        model assumes, so a rung can be recordable and still under water."""
        return self.inr_per_min > self.refusal_inr_per_min


def clear_cost_floor_inr_per_min_at(basis: SpeakingRateBasis) -> Decimal:
    """The Clear floor at a named speaking rate, at `MONEY_Q`. The one arithmetic.

    NO FX ARGUMENT, deliberately, and it is the same freeze `SELF_SERVE_COST_FLOOR_INR_PER_
    MIN` has always carried: this voice's own leg is priced per character in RUPEES, and the
    engine fee it shares with the other voice is struck at `PLANNING_USD_INR`. Exactly ONE
    input to this figure moves — the speaking rate — which is what makes a change in it
    readable as the measurement landing rather than as a currency tick.
    """
    return (
        _ex_tts_cost_inr_per_min() + tts_inr_per_call_minute(basis.chars_per_call_minute)
    ).quantize(MONEY_Q, rounding=ROUNDING)


def clear_cost_floor_at(basis: SpeakingRateBasis) -> ClearCostFloor:
    """The Clear floor at `basis`, carrying the basis and the frozen refusal beside it.

    ⚠ **THE NAME IS THE TIER TOKEN'S, NOT A VENDOR'S, AND IT IS DELIBERATELY UNRENAMED**
    (18 Sep 2026) — `ClearCostFloor`, `clear_cost_floor_inr_per_min_at` and the
    `clear_inr_per_min` columns and wire fields all spell the same historical name for the
    VALUE rung, and `VoiceTier` above argues in full why renaming one of them means renaming
    all of them. Sarvam is still this product's STT vendor and has nothing to do with this
    figure either way.
    """
    return ClearCostFloor(
        inr_per_min=clear_cost_floor_inr_per_min_at(basis),
        basis=basis,
        # Not `SELF_SERVE_COST_FLOOR_INR_PER_MIN`: that constant is DEFINED as this function
        # over the assumed basis three lines below, and naming it here would be a forward
        # reference at import time. One arithmetic, evaluated twice.
        refusal_inr_per_min=clear_cost_floor_inr_per_min_at(ASSUMED_SPEAKING_RATE),
    )


#: THE BASE CLEAR COST FLOOR: the worst-case cost of one Clear call-minute on our own
#: speech and model legs, no carrier, at `MONEY_Q`. DERIVED from
#: the legs above (see the table) — never typed. A pack's `clear_inr_per_min` is judged
#: against it on an engine with no floors of its own (`cost_floor_inr_per_min`), and a
#: committed bundle's rates by default (`committed_plan_margin`).
#:
#: The name keeps its pre-D-547 spelling because eleven readers across `admin/`, `tests/`
#: and this file use it; `cost_floor_inr_per_min(VALUE_VOICE_TIER)` is the same number by
#: the rung's name, and the door new code should use.
#:
#: ⚠ **IT IS THE FROZEN REFUSAL, AND SINCE D-557 IT IS NO LONGER THE ONLY FLOOR.** It is
#: this file's own function over the ASSUMED basis, so it cannot drift from the measured
#: figure by arithmetic — only by basis. `clear_cost_floor_at(basis)` is the same floor at
#: whatever the fleet's transcripts actually say, and the two are published side by side
#: (`billing/spend_routes`, `ops/config_routes`). The veto stays here, on the frozen one,
#: for D-556's reason one leg over: a refusal that moved with a measurement would make a
#: card recordable today and refused tomorrow because twenty more calls were answered.
SELF_SERVE_COST_FLOOR_INR_PER_MIN: Final[Decimal] = clear_cost_floor_at(
    ASSUMED_SPEAKING_RATE
).inr_per_min


# --- THE CARTESIA TIER: a SUBSCRIPTION + an ALLOTMENT + an OVERAGE -------------------------
#
# ⚠ **THIS BLOCK WAS REWRITTEN ON 9 SEP 2026 AND THE MODEL IT REPLACED WAS WRONG IN THE
# DIRECTION THAT FLATTERS US.** It priced ONE plan ($49 Startup), spread its fee over the
# minute count at which the allotment is exactly consumed, and called the result a cost
# FLOOR — ₹4.3639/min. That is the plan's BEST per-minute price and it is reachable only at
# ~2,315 Cartesia call-minutes a month, platform-wide. Below that count the fee does not
# shrink and the real cost is dearer (₹45.62/min at 100 min/mo); above it the model had
# nothing to say at all, because the overage rate was UNKNOWN. The founder read ₹4.3639
# under a column headed "COSTS US" and said it could not be right. It was not.
#
# WHAT CLOSED IT — EVIDENCE CLASS: VENDOR-PUBLISHED, direct correspondence. An email reply
# from **Ege Tinmaz, Product Support Engineer, Cartesia (ege.tinmaz@cartesia.ai)** to a
# pricing enquiry the founder sent, relayed by the founder on 9 Sep 2026. It outranks
# `docs/evidence/cartesia-tts-verification-2026-09-06.md`, which is a third-party research
# run whose own header stamps it REPORTED, and it is recorded in that file's ADDENDUM 3.
# **`cartesia.ai` was NOT fetched from this container** (still egress-blocked, re-measured
# 6 Sep 2026); nothing here was read from a web page by this repository.
#
# THE FIVE FACTS THE VENDOR STATED, and what each one changed:
#
# 1. **There is no usage-only workspace.** Every plan is a monthly subscription with an
#    included credit allotment; the closest thing to pay-as-you-go is enabling OVERAGES on
#    a paid plan, billed only beyond the allotment. (Unchanged — the research run had this.)
# 2. **The smallest paid path is Pro at $5/month with 100,000 credits**, overages switched
#    on from the subscription page once a card is on file. THIS IS THE FACT THAT MATTERS
#    MOST: the whole cost model assumed $49 Startup was the entry point, and it is not.
# 3. **The overage rates are $65 / $45 / $38 per 1M credits on Pro / Startup / Scale.** The
#    biggest UNKNOWN in this file is closed. The research run had those exact three figures
#    and DOWNGRADED them ("do not use ... floats around blogs; Cartesia's own FAQ did not
#    yield one"); the vendor has now stated them directly, so they are usable.
# 4. **TTS is 1 credit per character**, and the vendor puts a minute of AUDIO at ~750-800
#    credits. See `CARTESIA_VENDOR_CREDITS_PER_AUDIO_MINUTE` below — it is a CROSS-CHECK on
#    our chars-per-CALL-minute band, not a replacement for it.
# 5. **No platform fee and no annual minimum on self-serve**; the subscription is the only
#    fixed cost and can be paused or cancelled at any time.
#
# TWO LEGS THE VENDOR PRICED THAT ARE NOT OURS, said here because a reader meeting the mail
# will wonder: **Ink STT** (1-3 credits/second) and **Managed Agents** ($0.06/min, plus
# $0.014/min for a Cartesia-provided number). We use Cartesia for TTS only, so the only
# Cartesia leg on our bill is TTS credits. Neither is added below, and neither may be.
#
# **OPERATIONAL CONSTRAINT, not a price** (it answers the founder's India/GST question in
# the same mail): self-serve billing is USD, card only, and needs international + recurring
# payments enabled on the card. Enterprise/custom terms were referred to their business
# team and are OPEN — nobody has an answer and none is invented here.
#
# WHAT IS STILL GENUINELY UNKNOWN AFTER THIS MAIL: (a) the **Scale** plan's fee and
# allotment — the vendor gave only its overage rate, so Scale is NOT modelled below; the
# research run's "$299 / 8M" is REPORTED and is CORROBORATED to rounding by the vendor's own
# effective-rate figure (~$37/1M against $299/8M = $37.375/1M), which raises its confidence
# without making it a vendor statement of the fee. (b) Enterprise/custom terms.
#
# HARD RULE 7: none of this reaches `unit_cost_paid`. What a Cartesia minute actually costs
# this account is Phase D's operator-attested `TtsPriceAttestation` and
# `TtsPlanFeeAttestation`; these constants price the DECISION (the card's Cartesia column)
# and the margin model only.
#
# ⚠ **CHEAPEST BY COST IS NOT "THE PLAN TO BUY".** `cartesia_cheapest_plan` answers a money
# question and nothing else. Pro carries **3** TTS concurrency units against Startup's 5 and
# Scale's 15, and the evidence file's §A2 arithmetic (file tail: 4.8-7.2 contexts at steady
# state on ten lines, ~19-29 at the peak our sizing assumes) concludes that a self-serve
# plan below Scale is "a dead-air incident waiting for a busy morning". A 429 has no queue.
# So the plan actually bought is settled by OPERATIONS §2 gate 53's load test, not by this
# module, and every surface that renders the ladder says so.

#: One million credits — the unit the vendor quotes an overage rate in. Named because the
#: per-character conversion below divides by it and a bare `1000000` in that expression is
#: the kind of literal that gets mistaken for a character count.
_CREDITS_UNIT: Final[Decimal] = Decimal("1000000")

#: **1 credit = 1 character** on every Sonic model and every endpoint. VENDOR-PUBLISHED
#: (Tinmaz correspondence, 9 Sep 2026: "TTS is 1 credit per character"), which re-confirms
#: the research run's own VERIFIED reading. Written as a constant rather than assumed,
#: because every allotment below is quoted in credits and every consumption figure this
#: platform has is in characters, and that identity is the only thing joining them.
CARTESIA_CREDITS_PER_CHARACTER: Final[Decimal] = Decimal("1")

#: The vendor's own "~750-800 credits per minute of AUDIO" (same correspondence), as the
#: worst end of the range they gave. **THIS IS A CROSS-CHECK, NEVER A SUBSTITUTE FOR
#: `TTS_ASSUMED_CHARS_PER_CALL_MINUTE`, AND THE DENOMINATORS ARE DIFFERENT NUMBERS.** Theirs
#: is characters per minute of SYNTHESIZED AUDIO — the agent's mouth open, continuously.
#: Ours is characters per CALL-minute, wall-clock on a two-party phone call in which the
#: caller also speaks and both sides pause. The two are related by the agent's talk ratio:
#: our 540 chars/call-min against 750 chars/audio-min implies a talk ratio of 0.72, and the
#: 360 end implies 0.48. Both sit inside the plausible band for a receptionist agent, so the
#: vendor's figure RECONCILES with ours and neither replaces the other. Swapping 750 in for
#: 540 would silently re-state a call-minute as an audio-minute and inflate every cost on
#: this page by 39%. The band itself is still unmeasured (pilot gate 12); the admin spend
#: board's measured speaking rate is what retires it.
CARTESIA_VENDOR_CREDITS_PER_AUDIO_MINUTE: Final[Decimal] = Decimal("750")


@dataclass(frozen=True, slots=True)
class CartesiaPlan:
    """One Cartesia self-serve subscription: a monthly fee, an included allotment, an overage.

    THE SHAPE IS THE POINT. The model this replaced was `fee / allotment` — one number,
    true at exactly one volume. A subscription with an overage is a piecewise-linear cost
    curve, and every honest figure about it names the volume it was struck at. So nothing
    here is a per-minute constant: `monthly_inr` takes a volume and everything else is
    derived from it.

    EVIDENCE CLASS IS PER FIELD AND IS NOT UNIFORM. **Every OVERAGE rate is
    VENDOR-PUBLISHED** (Tinmaz correspondence, 9 Sep 2026) and so are **Pro's fee and
    allotment**. **Startup's fee and allotment are REPORTED** — the Comet research run in
    the same evidence file — CORROBORATED to rounding by the vendor's own effective
    included-credit figure (~$39/1M against $49/1.25M = $39.20/1M). Corroboration is not a
    vendor statement (hard rule 11), and it matters little here because Startup only becomes
    the cheapest plan above ~1,439 call-minutes a month, which this platform does not run.

    Money is Decimal throughout (hard rule 7); nothing is quantized inside the arithmetic,
    only at the per-minute boundaries a human reads.
    """

    #: The vendor's own name for the plan, lowercased. Crosses the wire to the ops console.
    plan_id: str
    #: The monthly subscription fee, USD. The ONLY fixed cost — the vendor states there is
    #: no platform fee and no annual minimum on self-serve.
    fee_usd: Decimal
    #: Credits included in the fee each month. 1 credit = 1 character.
    included_credits: Decimal
    #: What a credit costs PAST the allotment, USD per 1,000,000 credits.
    overage_usd_per_million_credits: Decimal
    #: TTS concurrency units this plan carries — NOT money, and published beside the price
    #: because the cheapest plan is not automatically the plan to buy (see the block header
    #: and evidence file §A2). **EVIDENCE CLASS: REPORTED** — the research run's concurrency
    #: table, which that file's own header stamps REPORTED whatever it labels a row; the
    #: Tinmaz correspondence does not mention concurrency. What it decides is settled by
    #: OPERATIONS §2 gate 53's load test, not by this number.
    tts_concurrency: int

    def fee_inr(self, usd_inr: Decimal) -> Decimal:
        """The subscription fee in rupees at a NAMED USD→INR rate, EXACT.

        **THE RATE IS AN ARGUMENT AND HAS NO DEFAULT, WHICH IS THE POINT** (founder,
        9 Sep 2026). Cartesia bills in dollars, so what this leg costs us moves with the
        rupee, and a hidden default is how a frozen number ends up on a screen headed
        "COSTS US" — the exact defect this file was rewritten for. Callers name the rate
        and therefore name its provenance: `PLANNING_USD_INR` for the planning figures and
        the refusal bound (D-768), or the live published quote
        (`core/fx.usd_inr_rate_now`) for anything an operator reads as today's cost.
        """
        return self.fee_usd * usd_inr

    def overage_inr_per_character(self, usd_inr: Decimal) -> Decimal:
        """What one character past the allotment costs, in rupees, EXACT and unquantized.

        Quantizing here would round a figure with four significant digits below the paisa
        (₹0.006175 at ₹95) to zero at `MONEY_Q` and make every overage free. It is a rate
        that gets multiplied by hundreds of thousands, so it stays exact until the product
        is taken.
        """
        return (
            self.overage_usd_per_million_credits
            * usd_inr
            / _CREDITS_UNIT
            / CARTESIA_CREDITS_PER_CHARACTER
        )

    @property
    def included_call_minutes(self) -> Decimal:
        """How many call-minutes the allotment covers at the worst-case speaking rate, EXACT.

        NO FX ARGUMENT, because an allotment is credits and not money: it is the one figure
        about a plan that a currency move cannot touch. The TOP of
        `TTS_ASSUMED_CHARS_PER_CALL_MINUTE`, for the same reason every other cost figure
        here takes it — a floor takes the worst case, and a chattier agent than assumed is
        the expensive direction. Pro's 100,000 credits cover ~185 call-minutes.
        """
        return self.included_credits / TTS_ASSUMED_CHARS_PER_CALL_MINUTE[1]

    def marginal_inr_per_call_minute(self, usd_inr: Decimal) -> Decimal:
        """What ONE MORE call-minute costs on this plan once the allotment is gone, EXACT.

        `overage x 540`. This is the figure a per-minute RETAIL RATE has to clear for the
        sale to make money on the margin, and — because the overage rate is now known — it
        is bounded, which the old model's "UNKNOWN past the allotment" was not.
        """
        return self.overage_inr_per_character(usd_inr) * TTS_ASSUMED_CHARS_PER_CALL_MINUTE[1]

    def monthly_inr_for_characters(self, characters: Decimal, *, usd_inr: Decimal) -> Decimal:
        """What this plan costs for a month in which `characters` were spoken, EXACT.

        `fee + overage x max(0, chars - allotment)`. **THE PRIMITIVE, because credits ARE
        characters** — every other cost function here reaches this one, and the ones that
        take call-minutes get there by multiplying by an ASSUMED speaking rate. A caller
        holding a real character count (`billing/tts_volume.fleet_cartesia_volume`) must use
        this door and skip the assumption entirely.

        Negative or zero counts return the bare fee rather than raising: a month in which
        nothing was spoken still costs the subscription, and that is a true answer. NO
        EARLY RETURN FOR THEM — `max(0, chars - allotment)` already yields exactly the fee,
        so the guard that used to sit here was a branch that could not change an answer.
        It was found by the ratchet and then by a revert-and-see-red that stayed GREEN:
        deleting the guard broke nothing, which is the proof that it was doing nothing.
        `test_a_month_in_which_nothing_was_spoken_still_costs_the_subscription` pins the
        behaviour that the arithmetic now provides on its own.
        """
        overage_characters = max(Decimal("0"), characters - self.included_credits)
        return self.fee_inr(usd_inr) + overage_characters * self.overage_inr_per_character(usd_inr)

    def monthly_inr(self, call_minutes: Decimal, *, usd_inr: Decimal) -> Decimal:
        """What this plan costs for a whole month of `call_minutes`, rupees, EXACT.

        The fee is paid whether or not the allotment is spoken, which is the whole reason
        this takes a volume: at 100 call-minutes a month Pro's ₹475 is ₹4.75 a minute and
        Startup's ₹4,655 is ₹46.55.

        ⚠ **THIS CONVERTS MINUTES TO CHARACTERS AT THE UNMEASURED WORST-CASE SPEAKING RATE**
        (`TTS_ASSUMED_CHARS_PER_CALL_MINUTE[1]`, 540 — pilot gate 12). That is right for
        MODELLING a volume nobody has run and wrong for reporting a month somebody has:
        `monthly_inr_for_characters` is the door for a measured month.

        No zero/negative guard here either, for the reason given on the primitive: a
        non-positive minute count multiplies to a non-positive character count, which that
        function already answers with the bare fee.
        """
        return self.monthly_inr_for_characters(
            call_minutes * TTS_ASSUMED_CHARS_PER_CALL_MINUTE[1], usd_inr=usd_inr
        )

    def exact_tts_inr_per_call_minute(self, call_minutes: Decimal, *, usd_inr: Decimal) -> Decimal:
        """This plan's TTS cost for ONE call-minute at that monthly volume, EXACT.

        `monthly_inr(v) / v`, UNQUANTIZED — the door for anything that SUMS this leg with
        another before a human reads it, which is `value_rung_tts_inr_per_char`'s contract one
        level up: multiply (or divide) exactly, quantize once at the end.

        ⚠ **IT EXISTS BECAUSE THE ALL-IN CURVE WAS ROUNDING TWICE.**
        `cartesia_cost_inr_per_call_minute` took the quantized twin below and quantized the
        sum again, which is a different answer from rounding once and is the defect
        `docs/BUILD-LOG.md` records against an invoice line. It hid at
        `PLANNING_USD_INR`, where the shared legs land exactly on `MONEY_Q` and the
        second rounding cannot bite; `ops/fx_rates.py` stores a published quote at SIX
        decimals, and the founder's decision of 9 Sep 2026 puts that quote on this curve.

        Raises on a non-positive volume for the quantized twin's reason, and the guard is
        here rather than duplicated there: "what does a minute cost in a month with no
        minutes" has no answer at any precision.
        """
        if call_minutes <= 0:
            raise ValueError(
                "a per-minute cost needs a positive monthly volume to divide by; "
                f"got {call_minutes}"
            )
        return self.monthly_inr(call_minutes, usd_inr=usd_inr) / call_minutes

    def tts_inr_per_call_minute(self, call_minutes: Decimal, *, usd_inr: Decimal) -> Decimal:
        """This plan's TTS cost for ONE call-minute at that monthly volume, at `MONEY_Q`.

        **THE DISPLAY DOOR: this leg and nothing added to it.** A caller that goes on to add
        the shared legs must use `exact_tts_inr_per_call_minute` and quantize the sum once —
        rounding here and again there is two roundings, and gives a different rupee.
        """
        return self.exact_tts_inr_per_call_minute(call_minutes, usd_inr=usd_inr).quantize(
            MONEY_Q, rounding=ROUNDING
        )


#: Cartesia **Pro**: $5/month, 100,000 credits, $65 per 1M credits past it, 3 TTS
#: concurrency units. VENDOR-PUBLISHED (Tinmaz, 9 Sep 2026) — "the smallest paid path".
#: The mail also mentions $5 of prepaid AGENT usage bundled with the plan; that is the
#: Managed Agents leg, which we do not buy, so it is not netted off anything here.
CARTESIA_PRO_PLAN: Final[CartesiaPlan] = CartesiaPlan(
    plan_id="pro",
    fee_usd=Decimal("5"),
    included_credits=Decimal("100000"),
    overage_usd_per_million_credits=Decimal("65"),
    tts_concurrency=3,
)

#: Cartesia **Startup**: $49/month, 1,250,000 credits, $45 per 1M past it, 5 TTS
#: concurrency units. The fee and allotment are the research run's (REPORTED), CORROBORATED
#: to rounding by the vendor's own effective included-credit rate (~$39/1M against
#: $49/1.25M = $39.20/1M); the overage rate is the vendor's directly.
CARTESIA_STARTUP_PLAN: Final[CartesiaPlan] = CartesiaPlan(
    plan_id="startup",
    fee_usd=Decimal("49"),
    included_credits=Decimal("1250000"),
    overage_usd_per_million_credits=Decimal("45"),
    tts_concurrency=5,
)

#: **SCALE IS NOT HERE, AND ITS ABSENCE IS A DECISION.** The vendor gave its OVERAGE rate
#: ($38 per 1M) and neither its fee nor its allotment; a plan cannot be modelled from one
#: of the three. The research run says $299 / 8M and the vendor's effective-rate figure
#: (~$37/1M) corroborates it to rounding — but corroboration of a REPORTED number is not a
#: vendor statement of it (hard rule 11), and Scale can only ever be the cheapest plan above
#: ~2,315 Cartesia call-minutes a month, which is a volume this platform is nowhere near.
#: The rate is kept so the day somebody learns the fee, the plan is one line.
CARTESIA_SCALE_OVERAGE_USD_PER_MILLION_CREDITS: Final[Decimal] = Decimal("38")

#: The plans we can actually be on, cheapest fee first. Iterated by every function below, so
#: adding Scale (or a grant tier) is one entry and no other edit.
CARTESIA_PLANS: Final[tuple[CartesiaPlan, ...]] = (CARTESIA_PRO_PLAN, CARTESIA_STARTUP_PLAN)


def ex_tts_cost_inr_per_min_at(usd_inr: Decimal) -> Decimal:
    """The three legs both voices share, at a NAMED USD→INR rate. EXACT, unquantized.

    ⚠ **ONLY THE ENGINE FEE MOVES WITH THE RATE, AND THE OTHER TWO ARE NOT AN OVERSIGHT.**
    The engine's platform fee is published in dollars ($0.01/min) and is genuinely
    FX-sensitive. Sarvam STT is priced in rupees, so there is nothing to convert. The LLM
    leg is dollars but stays at `PLANNING_USD_INR` whatever `usd_inr` is passed:
    `BASE_RATE_LLM_MODEL` is the model our plan rate is struck against, and converting it
    at a live quote would move TRD §10's fifteen cost points with a currency feed. It is
    ₹0.2411 of either floor, so at a live rate the gap between the two conversions is a
    fraction of a paisa per point of FX.
    """
    return (
        ENGINE_PLATFORM_FEE_USD_PER_MIN * usd_inr
        + stt_rate_inr_per_minute()
        + llm_cost_inr_per_minute(
            COST_FLOOR_REFERENCE_CALL_MINUTES, model=AZURE_OPENAI_DEFAULT_MODEL
        )
    )


def cartesia_cheapest_plan(call_minutes: Decimal, *, usd_inr: Decimal) -> CartesiaPlan:
    """The plan with the LOWEST TOTAL MONTHLY COST at this volume. A money answer only.

    Ties go to the earlier plan in `CARTESIA_PLANS` (the cheaper fee), which is the safer
    tie: a tie means the volume is exactly the crossover, and committing the smaller fee at
    that point costs nothing and can be left at any time.

    ⚠ NOT a recommendation, and the founder has in fact DECIDED the plan: **Pro** (9 Sep
    2026). What this answers is whether that decision is still the cheapest one at today's
    volume, which is the question the console asks it. Pro also carries 3 TTS concurrency
    units, which the evidence file's §A2 arithmetic says is not enough for ten lines at
    peak — so a move UP is settled by OPERATIONS §2 gate 53's load test, not by price.
    """
    return min(CARTESIA_PLANS, key=lambda plan: plan.monthly_inr(call_minutes, usd_inr=usd_inr))


def cartesia_cheapest_plan_for_characters(characters: Decimal, *, usd_inr: Decimal) -> CartesiaPlan:
    """The plan with the lowest total monthly cost for a MEASURED character count.

    `cartesia_cheapest_plan`'s twin on the measured side, and separate for
    `monthly_inr_for_characters`' reason: one takes a volume somebody is modelling, the
    other a count somebody took.
    """
    return min(
        CARTESIA_PLANS,
        key=lambda plan: plan.monthly_inr_for_characters(characters, usd_inr=usd_inr),
    )


def cartesia_tts_inr_per_call_minute(call_minutes: Decimal, *, usd_inr: Decimal) -> Decimal:
    """The TTS leg of one Cartesia call-minute at this monthly volume, on the cheapest plan."""
    return cartesia_cheapest_plan(call_minutes, usd_inr=usd_inr).tts_inr_per_call_minute(
        call_minutes, usd_inr=usd_inr
    )


def cartesia_cost_inr_per_call_minute(call_minutes: Decimal, *, usd_inr: Decimal) -> Decimal:
    """**WHAT A CARTESIA CALL-MINUTE COSTS US AT THIS MONTHLY VOLUME**, all-in, at `MONEY_Q`.

    The three shared legs plus the TTS leg at that volume on the cheapest plan. This is the
    number the ops console must print under a heading that says "costs us", and it is a
    CURVE: at ₹95 it is ₹6.44 at 100 call-minutes a month, ₹4.31 at 200 and ₹4.88 at 1,000.
    It is not monotonic, because the cheapest plan changes underneath it.

    Quantized ONCE, here, after the legs are summed exactly.
    """
    return (
        ex_tts_cost_inr_per_min_at(usd_inr)
        + cartesia_cheapest_plan(call_minutes, usd_inr=usd_inr).exact_tts_inr_per_call_minute(
            call_minutes, usd_inr=usd_inr
        )
    ).quantize(MONEY_Q, rounding=ROUNDING)


def cartesia_plan_marginal_cost_inr_per_min(plan: CartesiaPlan, *, usd_inr: Decimal) -> Decimal:
    """What ONE MORE call-minute costs us ALL-IN on `plan` once its allotment is gone.

    The plan's own overage per call-minute plus the three shared legs, at `MONEY_Q`. The
    dearest of these across `CARTESIA_PLANS` is the cost floor at that rate and the
    cheapest is `cartesia_best_marginal_cost_inr_per_min`, so a console can publish the
    band and both ends without re-deriving either.
    """
    return (
        ex_tts_cost_inr_per_min_at(usd_inr) + plan.marginal_inr_per_call_minute(usd_inr)
    ).quantize(MONEY_Q, rounding=ROUNDING)


def cartesia_cost_floor_inr_per_min_at(usd_inr: Decimal) -> Decimal:
    """**THE CARTESIA COST FLOOR AT A NAMED USD→INR RATE** — the worst marginal cost.

    ₹5.0256 at ₹95 (`PLANNING_USD_INR`), ₹5.2511 at ₹100. The founder's second decision of
    9 Sep 2026 lives here: Cartesia bills in dollars, this repository already pulls and
    publishes USD→INR every five minutes (`ops/fx_rates.py` → `core/fx.usd_inr_rate_now`),
    and a cost we actually pay in dollars must move with the rupee.

    This is the pure OVERAGE marginal rate and applies only ABOVE the included allotment,
    so it is the worst case rather than what a typical month costs; the BLENDED figure is
    `cartesia_cost_inr_per_call_minute`, and both belong on the console. The ₹6.00 Studio rate
    (D-728) clears cost against it by 16.2% at ₹95, under the 20% target.

    **THIS IS NOT THE REFUSAL THRESHOLD** — see `CARTESIA_COST_FLOOR_INR_PER_MIN`.
    """
    return (ex_tts_cost_inr_per_min_at(usd_inr) + _worst_marginal_tts(usd_inr)).quantize(
        MONEY_Q, rounding=ROUNDING
    )


def cartesia_best_marginal_cost_inr_per_min(usd_inr: Decimal) -> Decimal:
    """The CHEAPEST marginal cost any volume can reach, at a named rate — ₹3.9996 at ₹95.

    A retail rate at or below this loses money on every additional minute at every volume,
    which is why `cartesia_rung_breakeven_call_minutes` returns a stated absence for it
    rather than a break-even that does not exist.
    """
    return (
        ex_tts_cost_inr_per_min_at(usd_inr)
        + min(plan.marginal_inr_per_call_minute(usd_inr) for plan in CARTESIA_PLANS)
    ).quantize(MONEY_Q, rounding=ROUNDING)


def _worst_marginal_tts(usd_inr: Decimal) -> Decimal:
    """The dearest plan's overage per call-minute — the TTS half of the floor. EXACT."""
    return max(plan.marginal_inr_per_call_minute(usd_inr) for plan in CARTESIA_PLANS)


def cartesia_measured_cost_inr_per_call_minute(
    *, characters: Decimal, call_minutes: Decimal, usd_inr: Decimal
) -> Decimal | None:
    """**WHAT A CARTESIA CALL-MINUTE ACTUALLY COST US THIS MONTH**, at `MONEY_Q`, from two
    counts our own meter took — or `None` when the month has no minutes to divide by.

    The founder's complaint of 9 Sep 2026 answered with a measurement instead of a model:
    the cheapest plan for the CHARACTERS actually spoken, plus the three shared legs, over
    the call-minutes actually billed, converted at the rate named by the caller.
    **No speaking-rate assumption enters it** — that band is unmeasured (pilot gate 12) and
    is exactly what the two independent counts avoid needing.
    `billing/tts_volume.fleet_cartesia_volume` is where both counts come from.

    `None` rather than a zero or a raise when `call_minutes` is zero: a month in which
    nobody spoke a Studio minute has no cost PER MINUTE, and printing the whole
    subscription fee (or ₹0.00) against that heading would be a number that means neither.
    """
    if call_minutes <= 0:
        return None
    plan = cartesia_cheapest_plan_for_characters(characters, usd_inr=usd_inr)
    per_minute = plan.monthly_inr_for_characters(characters, usd_inr=usd_inr) / call_minutes
    return (ex_tts_cost_inr_per_min_at(usd_inr) + per_minute).quantize(MONEY_Q, rounding=ROUNDING)


def cartesia_plan_crossover_call_minutes(
    cheaper: CartesiaPlan = CARTESIA_PRO_PLAN,
    dearer: CartesiaPlan = CARTESIA_STARTUP_PLAN,
    *,
    usd_inr: Decimal,
) -> Decimal:
    """The monthly volume at which `dearer` stops costing more than `cheaper` — 1,439 min.

    FX-INVARIANT IN PRACTICE AND STILL AN ARGUMENT: both plans' costs scale by the same
    rate, so the crossover does not move with the rupee — but passing the rate keeps every
    money function in this block on one contract, and a future plan quoted in rupees would
    break that invariance silently if the rate were assumed here.

    DERIVED BY SEARCH, NOT TYPED, and not solved algebraically either: `monthly_inr` is
    piecewise-linear with a kink at each plan's allotment, so a closed form would have to
    case-split on which side of both kinks the answer falls and would be wrong the day a
    third plan or a grant tier is added. What IS guaranteed is that
    `cheaper.monthly_inr(v) - dearer.monthly_inr(v)` is non-decreasing in `v` (the cheaper
    plan's marginal rate is never below the dearer plan's — the whole reason it is cheaper
    at the bottom and dearer at the top), so bisection is exact for a monotone predicate.
    `tests/cost_floor_test.py` asserts that monotonicity rather than assuming it.

    Resolved to the whole minute, because the answer is read as "about 1,439 minutes a
    month" and a fractional call-minute is not a volume anyone acts on.
    """
    low, high = Decimal("0"), Decimal("1")
    # Bracket first: double until the dearer plan has caught up, so the search does not
    # depend on a hard-coded ceiling that a future plan's allotment could exceed.
    while cheaper.monthly_inr(high, usd_inr=usd_inr) < dearer.monthly_inr(high, usd_inr=usd_inr):
        low, high = high, high * 2
    while high - low > 1:
        # No `mid <= low or mid >= high` guard: the loop condition already forbids it.
        # `high - low >= 2` makes mid >= low+1 and mid <= high-1 for every integer pair,
        # ROUND_HALF_UP included (checked exhaustively over 23,000 states). The guard was
        # here and suppressed from coverage; a defensive arm that cannot be reached is not
        # a safety net, it is a line that makes the next reader look for a case that does
        # not exist — and on a hard-rule surface the ratchet counts a suppression exactly
        # like an untested branch, which is what surfaced it.
        mid = ((low + high) / 2).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        if cheaper.monthly_inr(mid, usd_inr=usd_inr) < dearer.monthly_inr(mid, usd_inr=usd_inr):
            low = mid
        else:
            high = mid
    return high


def cartesia_envelope_stable_call_minutes(*, usd_inr: Decimal) -> Decimal:
    """The volume past which the cheapest-plan cost curve only ever RISES, towards its
    asymptote — 2,315 call-minutes a month today. The bound every break-even search needs.

    Two facts make it computable rather than guessed. (1) Past the crossover the cheapest
    plan is the LAST entry in `CARTESIA_PLANS` and stays there, because the difference
    between two plans' monthly totals is non-decreasing in volume. (2) A single plan's cost
    per minute FALLS while the allotment is unspent (the fee is amortising) and RISES
    afterwards towards `shared + marginal` (the leftover `fee - overage x allotment` is
    negative on both plans, so the curve approaches its asymptote from below and never
    exceeds it). So above the greater of the crossover and the last plan's included
    minutes, cost per minute is bounded above by `cartesia_best_marginal_cost_inr_per_min`
    for ever.
    """
    last = CARTESIA_PLANS[-1]
    # No single-plan special case: with one plan `cartesia_plan_crossover_call_minutes`
    # compares it against ITSELF, the bracketing loop's strict `<` is never true, and it
    # returns 1 — so the `max` below already answers `included_call_minutes`, which is
    # exactly what the special case returned. Verified by evaluating both paths rather
    # than reasoned about. It too was suppressed from coverage; the same argument as the
    # bisect guard above applies.
    return max(
        cartesia_plan_crossover_call_minutes(CARTESIA_PLANS[0], last, usd_inr=usd_inr),
        last.included_call_minutes,
    )


@lru_cache(maxsize=256)
def cartesia_rung_breakeven_call_minutes(
    rate_inr_per_min: Decimal, *, usd_inr: Decimal
) -> Decimal | None:
    """**HOW MANY CARTESIA CALL-MINUTES A MONTH THIS RETAIL RATE NEEDS BEFORE IT STOPS
    LOSING MONEY AND STAYS THAT WAY**, platform-wide — or `None` when no volume is enough.

    The founder's decision of 9 Sep 2026 in one function: a margin is judged at ACTUAL
    volume, so every rung on the card has a volume below which it is underwater, and the
    console has to print it. At ₹95 and ₹6.00/min that volume is 111 call-minutes a month;
    at ₹8.00 it is 76.

    **"AND STAYS THAT WAY" IS LOAD-BEARING, NOT A FLOURISH.** The cost curve is not
    monotonic — it falls while a plan's allotment amortises and rises once the plan is into
    overage — so a rate can clear cost at 200 minutes, go underwater at 1,000 and clear it
    again at 1,800. Reporting the FIRST crossing would tell an operator a rung was safe at a
    volume it is not safe just above, which is the same class of half-truth as the ₹4.3639
    this whole model replaced. So the answer is the smallest whole volume from which the
    rate clears cost at that volume AND at every larger one.

    `None` when the rate does not clear `cartesia_best_marginal_cost_inr_per_min` — the
    cheapest per-minute cost any volume can reach. That rate loses money at every large
    volume however many minutes are sold, which is a different and worse fact than a high
    break-even and must not be rendered as a big number.

    SEARCHED, NOT SOLVED, and searched EXHAUSTIVELY over the only range where the answer can
    live: `cartesia_envelope_stable_call_minutes` proves cost is under the rate for ever
    above it, so the last underwater volume is a whole minute at or below that bound. A
    bisection would be wrong here for the same non-monotonicity the paragraph above
    describes; one upward pass over ~2,300 whole minutes is exact, and the bound is derived
    rather than typed so a third plan moves it automatically.

    **MEMOIZED, and that is what makes an exhaustive scan affordable on a route.** The pass
    costs ~18ms and the ops console renders SIX of them per card — plus six more for every
    scheduled card on the same response — which is a tenth of a second of Decimal arithmetic
    to answer a question whose inputs are six committed rates and one exchange rate. Safe to
    cache because the function is PURE over its two arguments: `CARTESIA_PLANS` and the
    speaking band are module constants, so nothing else can move the answer within a
    process. The cache is bounded and keyed by both arguments, so a live FX tick is a new
    key rather than a stale hit — the one property that would make this wrong if it did not
    hold.
    """
    if rate_inr_per_min <= cartesia_best_marginal_cost_inr_per_min(usd_inr):
        return None
    ceiling = cartesia_envelope_stable_call_minutes(usd_inr=usd_inr).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    last_underwater = Decimal("0")
    volume = Decimal("1")
    while volume <= ceiling:
        if cartesia_cost_inr_per_call_minute(volume, usd_inr=usd_inr) > rate_inr_per_min:
            last_underwater = volume
        volume += 1
    return last_underwater + 1


#: **THE FROZEN STRUCTURAL BOUND `credit_packs.card_refusals` REFUSES BELOW**, struck at
#: `PLANNING_USD_INR` (₹95 = $1, D-768): the shared legs (₹1.6911) plus the worst marginal
#: TTS cost (₹3.3345) = **₹5.0256/min**.
#:
#: ⚠ **THIS USED TO BE ₹4.3639 AND THAT NUMBER WAS A BEST CASE WEARING A FLOOR'S NAME.** It
#: was the $49 Startup fee spread over the 2,315 call-minutes at which its allotment is
#: exactly consumed — the cheapest a Cartesia minute can ever be on that plan, at a volume
#: this platform has never run, printed on the ops console under a column headed "COSTS US".
#: The founder read it on 9 Sep 2026 and said the Cartesia leg could not cost us that
#: little. He was right; the docstring it replaced said so itself ("THE TRUE WORST CASE IS
#: DEARER THAN THIS, AND BY AN UNKNOWN AMOUNT") and nothing acted on it.
#:
#: **WHY THE MARGINAL COST AND NOT THE AVERAGE.** A refusal threshold answers one question:
#: does selling one more minute at this rate make money? That is the MARGINAL cost, and it
#: is the only per-minute figure about a subscription that does not depend on a volume
#: nobody has measured. Taking the WORST of the plans' marginal rates makes it the figure
#: that holds on Pro, the plan the founder chose and the dearer of the two at the margin.
#:
#: **WHY IT IS FROZEN WHEN THE FOUNDER DECIDED THE FLOOR CONVERTS AT THE LIVE RATE.**
#: Both decisions of 9 Sep 2026 are honoured, in the two places they belong. This constant
#: is the REFUSAL, and a refusal that moves with a currency feed would make a card
#: recordable today and refused tomorrow on an FX tick alone — the outcome the founder
#: ruled out ("the rate card does not change"). So the hard veto stays on this fixed bound,
#: struck at the founder's planning rate, and the LIVE figure —
#: `cartesia_cost_floor_inr_per_min_at(<published quote>)` — is published loudly beside the
#: card with the rate and the instant it was struck at. A frozen refusal plus a live warning
#: is deliberate; a live refusal is a pricing decision made by a currency feed.
#:
#: **IT IS NOT A LOWER BOUND ON COST AT EVERY VOLUME, AND MUST NOT BE DESCRIBED AS ONE.**
#: Below ~150 call-minutes a month the real cost is HIGHER (₹6.44 at 100), because the
#: subscription is paid whether or not it is spoken; above Startup's crossover the real
#: marginal cost is lower (₹3.9996 all-in).
#:
#: EVIDENCE CLASS: VENDOR-PUBLISHED for the plan inputs (Tinmaz correspondence, 9 Sep 2026)
#: over VERIFIED-VENDOR-DOCS for the engine fee, with the SPEAKING RATE (540 chars per
#: call-minute, unmeasured — pilot gate 12) still the weakest input in the sum. Reaches no
#: bill (hard rule 7).
CARTESIA_COST_FLOOR_INR_PER_MIN: Final[Decimal] = cartesia_cost_floor_inr_per_min_at(
    PLANNING_USD_INR
)

#: The BEST marginal cost at the frozen rate: ₹3.9996/min all-in (Startup's $45/1M).
#: `cartesia_best_marginal_cost_inr_per_min` is the same quantity at a live rate.
CARTESIA_BEST_MARGINAL_COST_INR_PER_MIN: Final[Decimal] = cartesia_best_marginal_cost_inr_per_min(
    PLANNING_USD_INR
)

#: The WORST marginal TTS price per 10,000 characters at the frozen rate — Pro's $65/1M at
#: ₹95, ₹61.75. In the Sarvam rung's own unit (`TTS_INR_PER_10K_CHARS`) so TRD §10.1 can
#: state the two side by side and `check_docs_drift` §4b can diff them on both rungs, and it
#: is the MARGINAL rate rather than the old fee-over-allotment average for the floor's
#: reason: a per-character average is true at exactly one volume, a marginal rate is true at
#: every volume past the allotment. It is what `ops/model_pricing.reference_tts_price`
#: pre-fills the attestation form with, GREYED and never billable (hard rule 7).
CARTESIA_MARGINAL_TTS_INR_PER_10K_CHARS: Final[Decimal] = (
    _worst_marginal_tts(PLANNING_USD_INR) / TTS_ASSUMED_CHARS_PER_CALL_MINUTE[1] * _CHARS_UNIT
)

#: The volumes the ops console prints the cost curve at, in call-minutes a month,
#: platform-wide. Spelled once here rather than in the route, so the screen, the tests and
#: any doc that quotes the ladder are reading one list. The bottom rung is deliberately
#: below every pack rung's break-even, so the table always contains at least one row where
#: the card is underwater — a ladder that started above it would show a screen on which
#: everything is fine at every volume, which is the defect this whole change exists for.
CARTESIA_VOLUME_LADDER_CALL_MINUTES: Final[tuple[Decimal, ...]] = (
    Decimal("100"),
    Decimal("200"),
    Decimal("500"),
    Decimal("1000"),
    Decimal("2500"),
)

#: A voice tier — the property of an AGENT that decides which of a lot's two rates prices
#: its minutes (plan §2.1). Spelled here, in the lowest money module, because the two cost
#: floors are keyed by it and `credit_packs.py` / `list_rates.py` key their rates by it.
#:
#: ⚠ **THESE TOKENS WERE `"sarvam"` AND `"cartesia"` UNTIL 19 SEP 2026, AND THAT WAS A
#: DEFECT THIS FILE ARGUED ITSELF INTO.** The paragraph that stood here recorded the
#: reasons for keeping the vendor spellings — a money vocabulary repeated in two columns,
#: the frozen rate cells, the wire, `usage_events.meta.voice_tier` and the web client — and
#: then ended with the sentence that undid it: *"if it is ever renamed, the right name is
#: vendor-neutral (the client already reads `VOICE_TIER_LABELS` — 'Clear'), never the next
#: vendor's, or this paragraph gets written again."* It was renamed on the founder's
#: instruction, to exactly that name.
#:
#: **WHY THE OLD ARGUMENT DOES NOT SURVIVE ITS OWN PREMISE.** It was never that the vendor
#: names were right; it was that changing them cost a migration, a wire break and a
#: frontend change, and no lane that session was allowed to write a migration. That is a
#: scheduling fact, not a design one, and it had already produced the thing this repo calls
#: a defect: `"cartesia"` meant BOTH a rung and a TTS provider, so `voice_tier_label`'s
#: parameter was typed `TtsProvider | VoiceTier` — a union with a member that could arrive
#: from either side and no way to tell which was meant. With `clear`/`studio` the two
#: vocabularies are disjoint and that ambiguity is gone from the type.
#:
#: **THE VENDOR NAMES THAT STAYED, AND WHY THEY ARE NOT THE SAME THING.** Everything
#: spelled `cartesia_*` in this module — `cartesia_cheapest_plan`,
#: `cartesia_cost_inr_per_call_minute`, `CARTESIA_COST_FLOOR_INR_PER_MIN` — is arithmetic
#: over CARTESIA'S OWN plan ladder, in Cartesia's units, from Cartesia's quote. Those name
#: the vendor because the vendor is what they are about, and they would be wrong as
#: `studio_*` the day the Studio rung is served by somebody else. The rung is a PRICE a
#: client buys; the vendor is who we pay. This rename separates them and keeps them so.
#:
#: ⚠ **THE FREEZE CONSTRAINT DID NOT BIND HERE AND WILL BIND NEXT TIME.** A lot's two rates
#: are FROZEN at purchase by a trigger that refuses any UPDATE, so renaming a rung would
#: normally mean restating terms somebody had already bought. It did not: the founder
#: verified on the production host on 18 Sep 2026 that `credit_lots`, `organizations`,
#: `agents WHERE tts_provider='sarvam'` and `usage_events` were ALL EMPTY, and the rename
#: migration (`alembic/versions/`, 19 Sep 2026) REFUSES TO RUN against a non-empty
#: `credit_lots` rather than trusting that reading. **From the first sale onward the freeze
#: is back in force and these tokens cannot be renamed again without restating sold terms.**
VoiceTier = Literal["clear", "studio"]

#: THE VALUE RUNG, by name, so the ~dozen readers that mean "the cheaper of the two" stop
#: typing a token they have to look up. Since 19 Sep 2026 the constant and its value say
#: the same thing, which is the point of the rename: `VALUE_VOICE_TIER == "clear"` needs no
#: paragraph under it to be read correctly.
VALUE_VOICE_TIER: Final[VoiceTier] = "clear"

#: THE PREMIUM RUNG, by name, for `VALUE_VOICE_TIER`'s reason. It is spelled through a
#: constant so the pair reads as a ladder rather than as two unrelated strings.
PREMIUM_VOICE_TIER: Final[VoiceTier] = "studio"

#: Every voice tier, in card order (the value rung is the cheaper column). Iterated by the
#: pack guard, the card writer and the ops preview, so a third tier is added once, here.
VOICE_TIERS: Final[tuple[VoiceTier, ...]] = (VALUE_VOICE_TIER, PREMIUM_VOICE_TIER)

#: EVERY SPELLING A *STORED* RUNG MAY CARRY, mapped to the rung it names today.
#:
#: **THE PROBLEM THIS SOLVES IS THAT A RENAME CANNOT REACH THE ROWS.** D-630 renamed the
#: rungs from `sarvam` / `cartesia` to `clear` / `studio` on 19 Sep 2026. `credit_ledger`
#: and `platform_list_rates` are APPEND-ONLY under hard rule 4 — a database trigger refuses
#: an UPDATE — so every row written before that date still spells the rung the old way, for
#: ever, and rewriting them would be falsifying what was recorded on the day it was
#: recorded. A reader that knows only today's two tokens therefore meets a rung it cannot
#: name on rows that are perfectly good.
#:
#: **IT LIVES HERE BECAUSE TWO MODULES NEED IT AND TWO COPIES WOULD DRIFT.** It began as
#: `list_rates._VOICE_BY_NAME`, private to the rate-card key parser; `service
#: .voice_tier_usage` then needed the identical mapping to read a month's wallet debits, and
#: a second copy is the "two ways to say one thing" defect this repo refuses (D-103/D-105).
#: `rates.py` is the lowest money module and the one that already owns `VoiceTier`, so the
#: rung vocabulary — current spellings and historical ones alike — is written down once.
#:
#: The current spellings are DERIVED from `VOICE_TIERS` rather than retyped, so a third rung
#: is admitted here by adding it there. The two aliases are READ-ONLY: `pack_rate_key` and
#: `lots.split_meta` write only the current spelling, so nothing new can land under them, and
#: they retire the day no stored row predates D-630.
_VOICE_TIER_BY_STORED_NAME: Final[Mapping[str, VoiceTier]] = {
    **{tier: tier for tier in VOICE_TIERS},
    "sarvam": VALUE_VOICE_TIER,
    "cartesia": PREMIUM_VOICE_TIER,
}


def stored_voice_tier(name: str) -> VoiceTier | None:
    """The rung a STORED token names today, or `None` for one this build cannot place.

    A dict lookup rather than an `in VOICE_TIERS` membership test for the reason its
    predecessor gave: the test narrows nothing for the type checker, and the arm a `cast`
    would then need is an arm no test can reach — an unreachable branch in this package is
    an uncovered unit the ratchet scores with a budget of zero, and a coverage suppression
    scores as one too.

    ⚠ **`None` IS NOT "the cheaper rung" AND MUST NOT BE TREATED AS ONE.** What each caller
    does with it differs, and deliberately: `list_rates._parse_pack_rate_key` SKIPS the row
    (a rate card recorded for a pack id this build has forgotten is not a cell it can
    render), while `service.voice_tier_usage` RAISES (the rupees on that split were taken
    off a client's wallet and dropping them makes a statement disagree with its own ledger).
    Returning the answer rather than deciding for them is what lets both be right.
    """
    return _VOICE_TIER_BY_STORED_NAME.get(name)


#: WHAT A CLIENT SEES A TIER CALLED. Since 19 Sep 2026 this map is a CAPITALISATION and
#: nothing more — the tokens, the columns, the wire and the ledger all spell the rung the
#: same way, so a reader no longer has to hold two vocabularies to follow a rate from a
#: pack row to a client's screen. It still exists rather than being inlined as `.title()`,
#: because a label is a product decision and the day one of these rungs is called something
#: else on the website, this is the one line that changes.
#:
#: No client-facing surface in this product names a vendor as a product tier (founder,
#: 7 Sep 2026). A client buys "Clear" or "Studio"; which vendor speaks it is our business
#: and can change without a client-visible rename — which is exactly what happened to the
#: Clear rung on 18 Sep 2026 and cost the client nothing.
#:
#: The names are also deliberately not the ones the comparable product uses -- theirs are
#: `standard` and `premium` (TRD §10's Outpero reading, VERIFIED from their code), and a
#: ladder that copies its rungs' names reads as a copy of the product. They avoid ranking
#: language for a reason that outlives the naming: "basic" would be a claim about the Clear
#: voice this repo has no measurement to support, and TRD §10 already records one reader
#: misled by exactly that inference.
#:
#: ONE DEFINITION, SERVED NOT DUPLICATED. Every web surface renders the label the API sent
#: it (`tier_label`), the same discipline the marketing provenance test applies to money --
#: a second copy in TypeScript is how the two drift and a client meets both names.
VOICE_TIER_LABELS: Final[Mapping[VoiceTier, str]] = {
    VALUE_VOICE_TIER: "Clear",
    PREMIUM_VOICE_TIER: "Studio",
}

#: WHICH RUNG EACH TTS PROVIDER BILLS ON, in the money module rather than beside the
#: catalogue — because a tier is a PRICE, and this file is where a price lives.
_TIER_OF_TTS_PROVIDER: Final[Mapping[TtsProvider, VoiceTier]] = {
    "cartesia": PREMIUM_VOICE_TIER,
}


def voice_tier_label(voice: TtsProvider | VoiceTier) -> str:
    """The client-facing name of the rung a voice PROVIDER — or a TIER — bills on.

    ⚠ **IT TAKES EITHER VOCABULARY, AND IT DID NOT HAVE TO WHILE THEY SPELLED THE SAME.**
    Half this tree's callers pass `Voice.provider` (the picker, the ops curation table, the
    add-voice form, the client's unofferable sentence) and half pass a `VoiceTier` (the
    wallet, the pack card, the rate-card notice). The two Literals used to share their
    members, so one annotation covered both by accident; withdrawing the Sarvam TTS leg
    separated them for real, and widening the parameter is the honest repair — the
    alternative was a `cast` at a dozen call sites, which is the same widening with the
    type checker switched off.

    TOTAL over both, with no fallback label: every provider bills on a rung
    (`_TIER_OF_TTS_PROVIDER`) and every tier is its own. A minute is a different question
    with a different answer — `voices.voice_tier()` refuses a provider with no rung, because
    a label is something to render and a tier is something to charge against.
    """
    if voice in VOICE_TIER_LABELS:
        return VOICE_TIER_LABELS[cast("VoiceTier", voice)]
    return VOICE_TIER_LABELS[_TIER_OF_TTS_PROVIDER[cast("TtsProvider", voice)]]


# --- THE FLOORS OF THE ENGINE A DEPLOYMENT RUNS (D-681) ------------------------------
#
# `SELF_SERVE_COST_FLOOR_INR_PER_MIN` and `CARTESIA_COST_FLOOR_INR_PER_MIN` are the base
# pair: speech and model legs priced as if we ran them, with no carrier. ThinnestAI sells
# telephony, speech and model as one minute (D-687, D-688), so a card is judged against the
# engine the deployment runs (`cost_floor_inr_per_min(voice, engine=...)`):
#
# * Clear is sold on the voice band `Settings.thinnest_clear_voice_band` names: Studio,
#   ₹2.50 a minute, by default (D-792), or Premium, ₹2.00.
# * Studio is our Cartesia key on their stack: ₹1.50 a minute plus Cartesia's own synthesis
#   at its worst marginal plan rate, at the fleet's measured speaking rate and the live
#   dollar (`FloorInputs`, D-840).
# * Every ThinnestAI rupee carries the attested wallet top-up fee (`billing/cost_attestations`).
#
# The band rates are VENDOR-PUBLISHED in ThinnestAI's console (Voice section, founder-relayed
# 24 Oct 2026, D-878); the ₹1.50 is published, bring-your-own-keys.md:19-24 in the 07b
# snapshot. Neither is an invoice.
#
# On the engines that run on our own keys (`OWN_KEY_ENGINES`, D-1097) the floor is the vendors'
# published parts of a minute (`own_stack_costs`) plus our model, and on Studio Cartesia's
# synthesis. `fake` is judged at the base floors.
# Hard rule 7: a floor is a margin GUARD. Nothing here reaches `unit_cost_paid`, and the
# ThinnestAI minute is metered only at the rate an operator attests (`engine_minutes`).

#: ThinnestAI's Studio-band voice minute, VENDOR-PUBLISHED in their console (Voice section,
#: founder-relayed 24 Oct 2026, D-878). A floor input only; the billed cost is the attested
#: `studio` rate.
THINNEST_STUDIO_BAND_INR_PER_MIN: Final[Decimal] = Decimal("2.50")

#: ThinnestAI's Premium-band voice minute, VENDOR-PUBLISHED in their console (same reading,
#: D-878). A floor input only; the billed cost is the attested `premium` rate.
THINNEST_PREMIUM_BAND_INR_PER_MIN: Final[Decimal] = Decimal("2.00")

#: ThinnestAI's own-voice-key minute (BYOK scope `voice`), their phone line included:
#: VENDOR-PUBLISHED, `thinnest-findings/mirror/snapshots/2026-10-07b/pages/api-reference/
#: bring-your-own-keys.md:19-24`. A floor input only; the billed cost is the attested
#: `byok_voice` rate.
THINNEST_OWN_VOICE_INR_PER_MIN: Final[Decimal] = Decimal("1.50")

#: ThinnestAI's own-voice-and-own-model minute (BYOK scope `llm_voice`), their speech-to-text
#: and phone line included: VENDOR-PUBLISHED, `thinnest-findings/mirror/snapshots/2026-10-13/
#: pages/api-reference/bring-your-own-keys.md:18-20,26-29`. A floor input only; the billed
#: cost is the attested `byok_llm_voice` rate (D-764).
THINNEST_OWN_VOICE_AND_MODEL_INR_PER_MIN: Final[Decimal] = Decimal("1.00")

#: The call length our own model's floor half is quoted at: the same reference call
#: `agents/llm_models.QUOTED_CALL_MINUTES` quotes a model's per-minute cost at.
OWN_MODEL_FLOOR_CALL_MINUTES: Final = 5

#: The band minute Clear may be sold on (D-688), as above. Derived.
THINNEST_BAND_INR_PER_MIN: Final[Mapping[str, Decimal]] = MappingProxyType(
    {"premium": THINNEST_PREMIUM_BAND_INR_PER_MIN, "studio": THINNEST_STUDIO_BAND_INR_PER_MIN}
)


@dataclass(frozen=True, slots=True)
class FloorInputs:
    """The inputs of a cost floor that move, resolved once by the caller
    (`billing/floor_inputs.floor_inputs`) so every figure on one screen or one refusal is
    struck at the same basis.

    Founder, 20 Oct 2026 (D-840): the ThinnestAI floor is judged at what the fleet actually
    speaks and at the live dollar, not at TRD §10.1's assumed band and `PLANNING_USD_INR`, and
    it counts the payment gateway's fee on a client's top-up. That replaces, for this engine,
    the frozen refusal D-556 kept for the base pair: a ₹6.00 Studio minute judged at the frozen
    540 characters and ₹95 read a margin the measured fleet did not earn.
    """

    #: Characters of agent speech per call-minute the Studio voice's synthesis is struck at.
    speaking_rate: SpeakingRateBasis
    #: USD->INR the synthesis overage converts at, and which rung of the rate ladder said so.
    usd_inr: Decimal
    usd_inr_source: str
    #: The engine's attested wallet top-up fee as a fraction; None while unattested, when the
    #: floor omits it and `unattested` names it.
    wallet_fee: Decimal | None
    #: The payment gateway's attested fee on a client's top-up, as a fraction of the sale;
    #: None while unattested, with the same consequence.
    gateway_fee: Decimal | None

    @property
    def unattested(self) -> tuple[str, ...]:
        """The inputs the floor had to leave out, by subject."""
        missing: list[str] = []
        if self.wallet_fee is None:
            missing.append("thinnest_topup_fee")
        if self.gateway_fee is None:
            missing.append("razorpay_topup_fee")
        return tuple(missing)


def _with_wallet_fee(minute_inr: Decimal, inputs: FloorInputs) -> Decimal:
    return minute_inr * (Decimal("1") + (inputs.wallet_fee or Decimal("0")))


def studio_tts_inr_per_min(inputs: FloorInputs) -> Decimal:
    """Cartesia's synthesis per call-minute on a Studio call: the dearest plan's overage per
    character, at the live dollar, times the fleet's speaking rate. EXACT."""
    per_char = max(plan.overage_inr_per_character(inputs.usd_inr) for plan in CARTESIA_PLANS)
    return per_char * inputs.speaking_rate.chars_per_call_minute


def gateway_fee_inr_per_min(rate: Decimal, inputs: FloorInputs | None) -> Decimal:
    """The payment gateway's fee on the rupees a client paid for one minute sold at `rate`:
    a fraction of the SALE, so it belongs beside the cost floor rather than inside it. Zero
    while unattested (`FloorInputs.unattested` names it) or with no inputs. EXACT."""
    if inputs is None or inputs.gateway_fee is None:
        return Decimal("0")
    return rate * inputs.gateway_fee


def own_model_floor_inr_per_min(model: str, *, prompt_tokens: int | None = None) -> Decimal:
    """Our own model's cost per call-minute: the reference call at the model's catalogue
    price, but with OUR prompt size rather than `REFERENCE_CALL`'s 900 tokens, which every
    composed engine prompt exceeds (D-764). The model half of a floor on our model; a margin
    guard, never a price. What a call costs is metered from its tokens.

    `prompt_tokens` is the size `billing/own_model_prompt.floor_prompt_basis` resolves
    (measured calls, else the largest published prompt); without one, the engine's prompt
    ceiling (`own_model_prompt.CEILING_PROMPT_TOKENS`), the most any agent can send.

    Every input token is priced at the full input rate, cache hits included: the hit rate is
    measured per call (D-817) but not promised, and a floor must hold on a cold cache."""
    if prompt_tokens is None:
        from apps.api.billing.own_model_prompt import CEILING_PROMPT_TOKENS

        prompt_tokens = CEILING_PROMPT_TOKENS
    return _reference_call_inr_per_minute(
        OWN_MODEL_FLOOR_CALL_MINUTES,
        price=own_model_reference_inr_per_ktok(model),
        prompt_tokens=prompt_tokens,
    )


def _floor_own_model(engine: str | None) -> str | None:
    """The model a floor adds: always ours on an engine that runs on our own keys, and on
    ThinnestAI while our own model is switched on."""
    from apps.api.core.settings import get_settings

    settings = get_settings()
    on = engine in OWN_KEY_ENGINES or settings.thinnest_own_model
    return settings.thinnest_own_model_default if on else None


def _struck_at(engine: str | None, inputs: FloorInputs | None) -> FloorInputs:
    if inputs is None:
        raise ValueError(f"a {engine} cost floor is struck at FloorInputs; none were passed")
    return inputs


def cost_floor_inr_per_min(
    voice: VoiceTier,
    *,
    engine: str | None = None,
    clear_band: str | None = None,
    own_model: str | None = None,
    own_model_prompt_tokens: int | None = None,
    inputs: FloorInputs | None = None,
) -> Decimal:
    """THE ONE DOOR to a per-minute cost floor, by the TIER's name and the ENGINE's.

    A caller names the rung a rate is for, so a Studio rate cannot be judged against the
    lower Clear floor (that mistake would always pass). `engine` is the deployment's engine
    (`Settings.engine`); `None`, and any engine without a branch here, is the base pair —
    speech and model legs, no carrier. An unknown tier raises rather than defaulting to the
    cheaper floor. A branch per engine rather than a table: the engines differ in which legs
    they add, not only in a number.

    The base Clear floor is struck at the per-character figure `TTS_INR_PER_10K_CHARS`, a
    cost-model input that no minute is metered at.

    On ThinnestAI the floor is struck at `inputs` (D-840), which the caller resolves from the
    store and the fleet: the band minute (Clear) or the own-voice minute plus Cartesia's
    synthesis at the measured speaking rate and the live dollar (Studio), each minute with the
    attested wallet top-up fee. ThinnestAI without `inputs` raises: there is no frozen
    ThinnestAI floor any more. The Clear floor follows the band Clear is sold on:
    `clear_band`, or when omitted `Settings.thinnest_clear_voice_band` (D-688). While our own
    model is switched on (`Settings.thinnest_own_model`, D-764) both floors add that model's
    cost per minute (`own_model`, or when omitted the console default), and the Studio minute
    is the own-voice-and-model one. That cost is struck at `own_model_prompt_tokens`, which a
    caller holding the deployment's prompt basis passes; omitted, it is the engine's prompt
    ceiling. The gateway's fee is a fraction of the SALE and is added beside this floor
    (`gateway_fee_inr_per_min`), not inside it.

    An engine on our own keys is struck at the same inputs, from the published parts of its
    minute (`own_stack_costs.minute_parts`).
    """
    if voice not in (VALUE_VOICE_TIER, PREMIUM_VOICE_TIER):
        raise ValueError(f"no cost floor for voice tier {voice!r}")
    if engine != "thinnest" and engine not in OWN_KEY_ENGINES:
        return (
            SELF_SERVE_COST_FLOOR_INR_PER_MIN
            if voice == VALUE_VOICE_TIER
            else CARTESIA_COST_FLOOR_INR_PER_MIN
        )
    inputs = _struck_at(engine, inputs)
    if voice != VALUE_VOICE_TIER:
        floor = studio_minute_inr_per_min(
            engine=engine,
            inputs=inputs,
            own_model=own_model,
            own_model_prompt_tokens=own_model_prompt_tokens,
        ) + studio_tts_inr_per_min(inputs)
        return floor.quantize(MONEY_Q, rounding=ROUNDING)
    model = own_model or _floor_own_model(engine)
    model_half = (
        Decimal("0")
        if model is None
        else own_model_floor_inr_per_min(model, prompt_tokens=own_model_prompt_tokens)
    )
    if engine in OWN_KEY_ENGINES:
        parts = minute_parts(str(engine), clear=True, inputs=inputs)
        return (parts_total(parts) + model_half).quantize(MONEY_Q, rounding=ROUNDING)
    if clear_band is None:
        from apps.api.core.settings import get_settings

        clear_band = get_settings().thinnest_clear_voice_band
    floor = _with_wallet_fee(THINNEST_BAND_INR_PER_MIN[clear_band], inputs)
    return (floor + model_half).quantize(MONEY_Q, rounding=ROUNDING)


def studio_minute_inr_per_min(
    *,
    engine: str | None,
    inputs: FloorInputs | None,
    own_model: str | None = None,
    own_model_prompt_tokens: int | None = None,
) -> Decimal:
    """Every per-minute leg of a Studio minute EXCEPT Cartesia's synthesis and the gateway
    fee, on `engine`. EXACT, unquantized.

    Cartesia is left out because it is a monthly plan, not a per-minute price: a caller
    either adds its worst marginal rate (the floor above) or the month's plan bill spread
    over the month's minutes (`studio_cost_inr_per_min_at_volume`). The gateway fee is left
    out because it is a fraction of the SALE (`gateway_fee_inr_per_min`).

    On ThinnestAI this is their own-voice minute (₹1.50, or ₹1.00 with our model) with the
    wallet top-up fee, plus our model's cost while it answers calls. On our own keys it is the
    published line, fee or hosting, and hearing, plus our model. Any other engine is the base
    model's shared legs (`ex_tts_cost_inr_per_min_at`) at the inputs' dollar.
    """
    if engine in OWN_KEY_ENGINES:
        inputs = _struck_at(engine, inputs)
        answering = own_model or str(_floor_own_model(engine))
        return parts_total(
            minute_parts(str(engine), clear=False, inputs=inputs)
        ) + own_model_floor_inr_per_min(answering, prompt_tokens=own_model_prompt_tokens)
    if engine != "thinnest":
        return ex_tts_cost_inr_per_min_at(PLANNING_USD_INR if inputs is None else inputs.usd_inr)
    inputs = _struck_at(engine, inputs)
    model = own_model or _floor_own_model(engine)
    if model is None:
        return _with_wallet_fee(THINNEST_OWN_VOICE_INR_PER_MIN, inputs)
    return _with_wallet_fee(
        THINNEST_OWN_VOICE_AND_MODEL_INR_PER_MIN, inputs
    ) + own_model_floor_inr_per_min(model, prompt_tokens=own_model_prompt_tokens)


def studio_month_cartesia_bill_inr(
    characters: Decimal, *, usd_inr: Decimal, attested_bill_inr: Decimal | None = None
) -> Decimal:
    """What Cartesia bills us for a month in which the platform spoke `characters`. EXACT.

    The operator's attested invoice for the month when there is one (`ops/model_pricing
    .TtsPlanFeeAttestation`: what the card statement says, so GST or a card's forex charge
    is in it if they were charged), else the list price of the cheapest plan for those
    characters: its fee plus any overage, at `usd_inr`.
    """
    if attested_bill_inr is not None:
        return attested_bill_inr
    plan = cartesia_cheapest_plan_for_characters(characters, usd_inr=usd_inr)
    return plan.monthly_inr_for_characters(characters, usd_inr=usd_inr)


def studio_cost_inr_per_min_at_volume(
    *,
    call_minutes: Decimal,
    characters: Decimal,
    minute_inr: Decimal,
    usd_inr: Decimal,
    attested_bill_inr: Decimal | None = None,
) -> Decimal | None:
    """What a Studio minute costs on average in a MONTH of `call_minutes` and `characters`:
    the per-minute legs (`minute_inr`, the gateway fee included when the caller adds it)
    plus the month's Cartesia bill spread over the month's minutes. At `MONEY_Q`.

    Both volumes must be WHOLE-MONTH figures. Dividing a whole month's plan fee by the
    minutes of a month that is a third over would triple the fee's share of a minute, so a
    caller holding a month in progress projects it first (the ops rate card does). `None`
    when there are no minutes to divide by.
    """
    if call_minutes <= 0:
        return None
    bill = studio_month_cartesia_bill_inr(
        characters, usd_inr=usd_inr, attested_bill_inr=attested_bill_inr
    )
    return (minute_inr + bill / call_minutes).quantize(MONEY_Q, rounding=ROUNDING)


@lru_cache(maxsize=256)
def studio_breakeven_call_minutes(
    rate_inr_per_min: Decimal,
    *,
    minute_inr: Decimal,
    chars_per_call_minute: Decimal,
    usd_inr: Decimal,
) -> Decimal | None:
    """The fewest Studio call-minutes a month, platform-wide, from which `rate_inr_per_min`
    covers the minute's cost at that volume and at every larger one — or `None` when no
    volume does.

    `minute_inr` is every per-minute leg but Cartesia (`studio_minute_inr_per_min` plus the
    gateway fee on this rate); Cartesia is its plan bill at `chars_per_call_minute`. Below the
    plan's allotment this is `fee / (rate - minute_inr)`; past it the overage joins the
    per-minute cost. Searched rather than solved, for `cartesia_rung_breakeven_call_minutes`'
    reason: the cheapest-plan curve is not monotonic, so "and stays that way" needs every
    volume up to the point past which the curve only rises towards `minute_inr` plus the
    cheapest overage. That point, `cartesia_envelope_stable_call_minutes`, is quoted at the
    assumed 540 characters a minute, so it is rescaled to this speaking rate.
    """
    # Rejected: `cartesia_rung_breakeven_call_minutes`, the base engine's curve. It prices the
    # other legs as the base model's shared legs at the assumed 540 characters a minute and
    # leaves out the gateway fee, so on ThinnestAI it answers for a minute nobody sells.
    if chars_per_call_minute <= 0:
        raise ValueError("a speaking rate must be positive")
    cheapest_overage = min(plan.overage_inr_per_character(usd_inr) for plan in CARTESIA_PLANS)
    if rate_inr_per_min <= minute_inr + cheapest_overage * chars_per_call_minute:
        return None
    ceiling = (
        (cartesia_envelope_stable_call_minutes(usd_inr=usd_inr) + 1)
        * TTS_ASSUMED_CHARS_PER_CALL_MINUTE[1]
        / chars_per_call_minute
    ).quantize(Decimal("1"), rounding=ROUND_CEILING)
    last_underwater = Decimal("0")
    volume = Decimal("1")
    while volume <= ceiling:
        bill = studio_month_cartesia_bill_inr(volume * chars_per_call_minute, usd_inr=usd_inr)
        if minute_inr + bill / volume > rate_inr_per_min:
            last_underwater = volume
        volume += 1
    return last_underwater + 1


# --- THE ONE GROSS-MARGIN FLOOR, AND THE ONE FORMULA (hoisted from credit_packs) ------
#
# `MIN_GROSS_MARGIN` used to live in `billing/credit_packs.py`, beside the prepaid packs
# that were the only thing checking a margin. A committed-volume BUNDLE plan
# (`plans.monthly_fee` / `included_min` / `overage_rate`) sells minutes too, and nothing
# verified ITS rates cleared the same floor — so an operator could agree a bundle below
# cost by accident. That is a second caller for the same invariant, and a second COPY of
# the constant would be exactly the "two ways to say one thing" defect the repo forbids:
# the two would drift the day one is edited, and a founder reading "20% floor" would have
# to know which module's 20% they were reading. So the floor and its formula live HERE, in
# the lowest money module, next to the cost floor they are always compared against, and
# `credit_packs.py` imports them. This is the same move `MONEY_Q`/`ROUNDING` already made
# for the rounding facts one section up, and for the same reason.
#
# Gross margin here is `(rate - cost) / rate` — the fraction of each retail rupee that is
# NOT supplier cost. Founder-approved: no minute may be sold below 20% margin, which caps
# how deep a volume bonus (packs) or how thin a bundle rate (plans) may go.
MIN_GROSS_MARGIN: Final[Decimal] = Decimal("0.20")


def gross_margin_ratio(*, rate: Decimal, cost: Decimal) -> Decimal:
    """`(rate - cost) / rate`, EXACT and unquantized. NUMERIC in, NUMERIC out (hard rule 7).

    The one definition of gross margin, so the prepaid pack guard and the committed-bundle
    guard cannot disagree about what the word means. Unquantized because callers divide by
    it or compare it against a fraction floor — rounding here would round twice.

    `rate` must be positive: a zero or negative retail rate has no defined margin (you
    cannot express a supplier cost as a fraction of nothing), and it is a below-cost sale
    the caller has already decided to refuse. Callers guard `rate > 0` before asking;
    `committed_plan_margin` below does exactly that.
    """
    return (rate - cost) / rate


# --- THE COMMITTED-VOLUME BUNDLE MARGIN GUARD (D-469) ---------------------------------
#
# WHY THIS LIVES IN THE COST MODEL AND NOT IN `plans.py` OR `terms.py`. `plans.py` answers
# "which dated row is in effect"; `terms.py` is the writer of a row. Neither knows what a
# minute COSTS — that is this module's whole subject, and the margin of a bundle is a
# statement about a rate against `SELF_SERVE_COST_FLOOR_INR_PER_MIN` and `MIN_GROSS_MARGIN`,
# both of which live here. Putting the computation here keeps it a pure function of the two
# founder-approved constants beside it, exactly as `credit_packs.pack_rate_margin` sits
# beside them for the prepaid motion, and keeps the admin write path (`admin/routes.py`) a thin
# caller that decides POSTURE (refuse vs warn) rather than arithmetic.
#
# The effective committed per-minute rate of a bundle is `monthly_fee / included_min`: the
# retainer buys `included_min` minutes, so that division is what the client actually pays
# for each bundled minute. The overage rate is `overage_rate` directly. Either may be UNSET
# (`None`), and unset is NOT zero (the null-semantics rule `terms.CommercialTerms` and
# `admin/routes.CommercialTermsIn` both state): a bundle with no `included_min` quotes no
# committed rate to check, and an unset `overage_rate` quotes no overage to check.


@dataclass(frozen=True, slots=True)
class RateMargin:
    """One retail per-minute rate, judged against the cost floor and the margin target.

    `below_cost` and `below_target` are DISJOINT and each drives a different posture at the
    write path: a rate below cost is a guaranteed loss (refused server-side), a rate at or
    above cost but under `MIN_GROSS_MARGIN` is a deliberate thin-margin call (warned, not
    refused). `margin` is `None` only when the rate is non-positive, where the ratio is
    undefined — the rate is still `below_cost` (a free or negative minute is a loss), it
    simply has no fraction to display.

    `cost` is CARRIED rather than left to the caller because there are two floors now
    (D-547) and a verdict that does not say which one it was struck against is a verdict a
    reader has to guess at — the ops console's card preview renders twelve of these side by
    side, six against `SELF_SERVE_COST_FLOOR_INR_PER_MIN` and six against
    `CARTESIA_COST_FLOOR_INR_PER_MIN` (₹3.1491 and ₹5.0256 — both DERIVED, so quote them
    from the constants rather than from here).
    """

    rate: Decimal
    cost: Decimal
    margin: Decimal | None
    below_cost: bool
    below_target: bool


def rate_margin(rate: Decimal, *, cost: Decimal, target: Decimal = MIN_GROSS_MARGIN) -> RateMargin:
    """Judge one rate. `below_cost` strictly (`rate < cost`); `below_target` only when the
    rate clears cost yet the margin falls under the target.

    Public since D-547: the credit-pack guard (`credit_packs.pack_rate_margin`) and the
    ops console's card preview judge twelve rates with it, and the committed-bundle guard
    below judges two — one verdict shape, one posture (refuse below cost, warn below
    target), so a screen and a test can never disagree about what "thin" means."""
    below_cost = rate < cost
    margin = gross_margin_ratio(rate=rate, cost=cost) if rate > 0 else None
    below_target = margin is not None and not below_cost and margin < target
    return RateMargin(
        rate=rate, cost=cost, margin=margin, below_cost=below_cost, below_target=below_target
    )


@dataclass(frozen=True, slots=True)
class CommittedPlanMargin:
    """The margin verdict on a committed-volume bundle's two client rates.

    `committed` / `overage` are `None` when that rate is unset — nothing to judge, not a
    zero. `below_cost()` / `below_target()` name the rates that tripped each line, so the
    caller can build a message and a log line that say WHICH rate is the problem.
    """

    effective_committed_rate: Decimal | None
    committed: RateMargin | None
    overage: RateMargin | None

    def _judged(self) -> tuple[tuple[str, RateMargin], ...]:
        """The rates that were actually set, by name — an unset rate is judged by nothing."""
        pairs = (("committed", self.committed), ("overage", self.overage))
        return tuple((name, rm) for name, rm in pairs if rm is not None)

    def below_cost(self) -> tuple[str, ...]:
        """Names of the set rates priced below the cost floor — a guaranteed loss."""
        return tuple(name for name, rm in self._judged() if rm.below_cost)

    def below_target(self) -> tuple[str, ...]:
        """Names of the set rates at/above cost but under `MIN_GROSS_MARGIN`."""
        return tuple(name for name, rm in self._judged() if rm.below_target)


def committed_plan_margin(
    *,
    monthly_fee: Decimal | None,
    included_min: int | None,
    overage_rate: Decimal | None,
    cost: Decimal = SELF_SERVE_COST_FLOOR_INR_PER_MIN,
    target: Decimal = MIN_GROSS_MARGIN,
) -> CommittedPlanMargin:
    """The gross margin of a committed bundle's committed and overage rates at the cost floor.

    Pure and total: every argument may be `None` (unset), and unset yields a `None` verdict
    for that rate rather than a judged zero — the load-bearing null semantics
    `CommercialTerms` states. A committed rate exists only when BOTH `monthly_fee` and a
    POSITIVE `included_min` are set; `included_min` of 0 (or unset) means no minutes are
    bundled, so there is no committed per-minute rate to judge — every minute is overage.

    `cost`/`target` are arguments with the founder-approved defaults so a test can pin an
    exact case without reaching into module state, mirroring `credit_packs.pack_rate_margin`.
    Decimal throughout (hard rule 7): the division uses `Decimal(included_min)`, never a
    float, and the effective rate is left EXACT for the margin ratio — callers that display
    it quantize once at the boundary.
    """
    if monthly_fee is not None and included_min is not None and included_min > 0:
        effective = monthly_fee / Decimal(included_min)
    else:
        effective = None
    committed = None if effective is None else rate_margin(effective, cost=cost, target=target)
    overage = None if overage_rate is None else rate_margin(overage_rate, cost=cost, target=target)
    return CommittedPlanMargin(
        effective_committed_rate=effective, committed=committed, overage=overage
    )


#: The plan tiers whose every minute is charged at a published list price, with no
#: included allowance in front of it. Spelled once because three places branch on it —
#: the meter's `charge_for_call`, the runway framing and `billing.service
#: .calling_revenue_inr` — and a fourth tier added to one of them and not the others is a
#: wallet that stops draining.
#:
#: ⚠ **`prepaid` JOINED IT WITH D-521, WHICH IS ALSO WHEN THIS SET STOPPED BEING THE
#: EXCEPTION.** It is now what a new account gets (`tenancy/models.DEFAULT_PLAN_TIER`)
#: and what every existing account was migrated to (`a8d3f61c04e7`); `managed` is the
#: deliberate exception an operator sets for a client invoiced on a retainer. Nothing
#: reading this tuple had to change for that — every one of them asks "does this account
#: pay from a wallet", which is exactly what membership here means, and the answer simply
#: became yes for most tenants.
#:
#: **IT IS NO LONGER THE SAME SET AS `compliance/service.SELF_SERVE_TIERS`**, which used
#: to be an alias of this name. That one answers a different question — "did a stranger
#: sign this account up unattended?" — and keeps its two members, because `prepaid` is a
#: tier an OPERATOR creates for a client they have met. Aliasing them again would put the
#: stranger-signup hold queue (`admin/holds.py`) in front of every client on the
#: platform, which is not what it is for.
PREPAID_TIERS: Final = ("prepaid", "self_serve", "trial")


def prepaid_billed_inr(*, minutes: Decimal, self_serve_rate: Decimal) -> Decimal:
    """What a PREPAID client is charged for `minutes` of calling. Never what we paid.

    THE DEFECT THIS EXISTS FOR (P1.1/P1.3). `charge_for_call` was debiting the prepaid
    wallet with `cost.total_inr` — the engine's charge to US, ~₹2/min — while the runway
    framing on the client's own screen priced the same minute at `self_serve_inr_per_min`
    (₹5.00). The balance drained at a third of the advertised rate and Calevate booked
    zero gross margin on the entire self-serve motion. `spend_state.spend_used` had the
    same two-numbers-in-one-column problem one layer up, where it is the ceiling a client
    sets for themselves and the figure we print for them.

    So: THIS answers "what does the client owe", `cost.total_inr` answers "what did we
    pay", and they are never the same variable again. `unit_cost_paid` on the ledger row
    and the admin margin panel keep the second, because margin is the difference and a
    deployment that overwrote the paid side could never compute it, including
    retrospectively.

    **PREPAID ONLY, and it used to answer for managed tenants too.** It took a
    `marginal_rate` and, for a managed tier, returned `rate x minutes` — a SECOND way of
    pricing a managed month beside `billing.service.priced_overage`, which is what the
    panel and the invoice use. The two agreed only while a plan quoted a single overage
    rate; the meter now asks `priced_overage` what the month costs with this call and
    without it, so there is one rule and this function is the prepaid half of it. The
    managed arguments that lived here have moved with the branch: `priced_overage`
    carries "an unpriced plan accrues nothing, and a list price is deliberately not
    substituted for one".

    **PREPAID IS EXACT.** Every minute is charged at the list price — there is no
    included allowance to net off — so this IS their bill, and it is priced from the same
    config value the runway and the top-up flow read, which is what `config.py` already
    promised and only two of the three honoured.

    Quantized ONCE, at the end, with the explicit mode — the rate is a per-minute price
    with more precision than a rupee amount has, and rounding the multiplication rather
    than the rate is what keeps `rate x minutes` reading back as the product it was.
    """
    if minutes <= 0 or self_serve_rate <= 0:
        return Decimal("0").quantize(MONEY_Q, rounding=ROUNDING)
    return (self_serve_rate * minutes).quantize(MONEY_Q, rounding=ROUNDING)


# --- THE CLIENT BILLING INCREMENT (D-681) ---------------------------------------------
#
# A client's call is billed in whole 30-second steps, rounded up, on every engine
# (founder, 7 Oct 2026): 1s bills 0.5 min, 31s bills 1.0 min, and a call with no talk time
# bills nothing. It is a rule about what the CLIENT is charged and nothing else — the
# ledger's `telephony_s` row keeps the measured seconds, and our supplier legs stay metered
# the way each vendor bills them (`TELEPHONY_PULSE_SECONDS`, `engine_minutes.PULSE_SECONDS`).
#
# It applies to calls that ended from `CLIENT_PULSE_EFFECTIVE_FROM` on. A call before that
# was billed by the second and stays so: re-rendering a closed month at the new increment
# would re-price a month a client has already been billed for (Terms §6.1).
#
# One rule in two spellings, because the month is priced in SQL and a call in Python: the
# wallet debit and the managed counter call `client_billed_minutes`, and every reader that
# sums a month's minutes from the ledger applies `CLIENT_BILLED_SECONDS_SQL` per row. Both
# are built from the same constants and `tests/client_billing_pulse_test.py` runs them
# against each other.

#: The client billing increment, in seconds.
_CLIENT_PULSE_WHOLE_SECONDS: Final = 30
CLIENT_PULSE_SECONDS: Final[Decimal] = Decimal(_CLIENT_PULSE_WHOLE_SECONDS)

#: 00:00 IST on 7 Oct 2026, the founder's decision date: calls that ended from here on are
#: billed in steps, and every earlier call keeps the by-the-second figure it was billed at.
_CLIENT_PULSE_EFFECTIVE_FROM_ISO: Final = "2026-10-06T18:30:00+00:00"
CLIENT_PULSE_EFFECTIVE_FROM: Final[datetime] = datetime.fromisoformat(
    _CLIENT_PULSE_EFFECTIVE_FROM_ISO
)


def pulsed_seconds(seconds: Decimal, *, pulse: Decimal) -> Decimal:
    """`seconds` rounded UP to whole pulses; zero or less is zero pulses. EXACT."""
    if seconds <= 0:
        return Decimal("0")
    return (seconds / pulse).to_integral_value(rounding=ROUND_CEILING) * pulse


def client_billed_seconds(duration_s: Decimal, *, at: datetime) -> Decimal:
    """The seconds a client is billed for one call that ended at `at`: whole 30-second
    steps, rounded up — or the measured seconds for a call before the increment began."""
    if at < CLIENT_PULSE_EFFECTIVE_FROM:
        return duration_s
    return pulsed_seconds(duration_s, pulse=CLIENT_PULSE_SECONDS)


def client_billed_minutes(duration_s: Decimal, *, at: datetime) -> Decimal:
    """The minutes a client is billed for one call — `ceil(seconds / 30) x 0.5`. EXACT.

    A multiple of 0.5 for every call under the increment, so it needs no quantizing before
    it is multiplied by a rate.
    """
    return client_billed_seconds(duration_s, at=at) / _SECONDS_PER_MINUTE


#: `client_billed_seconds` over one `usage_events` row, as SQL over its `qty` and
#: `occurred_at`. A `telephony_s` row is one call (`ux_usage_events_tenant_call_unit`)
#: stamped at the call's end, so rounding the row up is rounding the call up. Literals only,
#: so `scripts/check_raw_sql` can trace every character to this file.
CLIENT_BILLED_SECONDS_SQL: Final = (
    f"(CASE WHEN occurred_at >= TIMESTAMPTZ '{_CLIENT_PULSE_EFFECTIVE_FROM_ISO}' "
    f"THEN CEIL(GREATEST(qty, 0) / {_CLIENT_PULSE_WHOLE_SECONDS}) "
    f"* {_CLIENT_PULSE_WHOLE_SECONDS} ELSE qty END)"
)


# --- the MODEL SURCHARGE: the client's half of D-454's choice (D-455) -----------------
#
# **THE DEFECT THIS CLOSES.** D-454 gave a client a picker over `AZURE_OPENAI_MODELS`, and
# `llm_cost_inr_per_minute` above records that `gpt-4.1-mini` costs us 2.7x the default on
# both token legs. Nothing downstream priced that: `plans` had no model column,
# `prepaid_billed_inr` and `billing.service.priced_overage` price MINUTES at the plan's
# rate, and neither takes a model. So the dearer model was pure margin loss — a client
# could move their whole account onto it and their bill moved by exactly ₹0.00. The
# paragraph on `llm_cost_inr_per_minute` still stands unchanged and is the reason THIS is
# a separate number: our supplier cost is not a client price and must never be published
# as one. What a client pays for the upgrade is a term of their PLAN
# (`plans.llm_model_surcharge`), decided by a founder, and it is quoted per minute like
# every other rate on that row.
#
# **A SURCHARGE, NOT A REPLACEMENT RATE**, and that is what makes it shippable: the plan's
# per-minute rate stays the base, a NULL surcharge reproduces today's arithmetic exactly on
# every existing plan, and the base-rate model is free of change by construction. There is
# no repricing of live plans anywhere in this change.

#: The model the plan's per-minute rate is struck AT. Any other model a client CHOOSES is
#: an upgrade and carries the plan's surcharge.
#:
#: **THE FROZEN CONSTANT, NOT `Settings.azure_openai_model`, AND THE OPPOSITE CHOICE FROM
#: `agents/llm_models.platform_default_model()`.** That function reads the live setting
#: because it answers "what will an agent RUN"; this answers "what was the price struck
#: for", which is a fact about a rate card and must not move when an operator flips a
#: console switch. If it read the live setting, flipping the platform default would
#: silently re-classify every historical minute — the ledger stamp
#: (`usage_events.meta.llm_model`) exists precisely so a past call's model survives the
#: live rows moving, and a baseline that moved would throw that away one layer up.
BASE_RATE_LLM_MODEL: Final = AZURE_OPENAI_DEFAULT_MODEL

#: The `llm_model_source` values that mean **the client chose it** (`agents/llm_models.py`
#: resolves `agent` -> `organization` -> `platform`).
#:
#: **`platform` IS DELIBERATELY ABSENT, AND IT IS THE SAFETY PROPERTY OF THIS WHOLE
#: FEATURE.** `platform` means nobody on the client's side picked anything — the model is
#: whatever `Settings.azure_openai_model` happens to be. An operator flipping that switch
#: would otherwise raise the bill of every client who had never touched the picker, on the
#: next call, with no consent and no notice. A surcharge is the price of an upgrade the
#: client asked for; an upgrade we imposed is our cost.
CLIENT_CHOSEN_LLM_SOURCES: Final[frozenset[str]] = frozenset({"agent", "organization"})


def is_surchargeable_llm_model(model: str | None) -> bool:
    """Is this model an UPGRADE on the one the plan's rate is struck at — i.e. dearer?

    **IT USED TO MEAN "NOT THE BASE MODEL", AND THAT BROKE THE DAY A CHEAPER MODEL EXISTED.**
    While every choosable model was an Azure one dearer than `gpt-4o-mini`, "not the base"
    and "an upgrade" were the same set, and `surchargeable_models_are_dearer()` below existed
    precisely to fail the day they stopped being. They stopped being on the multi-provider
    offering: `gemini-2.5-flash-lite` lists at $0.10/$0.40 against the base model's
    $0.15/$0.60 — CHEAPER on both legs. Under the old test a client moving onto it would have
    been charged the plan's upgrade surcharge **for saving us money**, which is not a pricing
    disagreement but a charge for something we did not supply.

    **SO THE SURCHARGE FLOORS AT ZERO, AND THERE IS NO NEGATIVE ARM.** A model at or below the
    base rate on either leg is simply not surcharged; it is not a credit. The rejected
    alternative was a signed differential that discounts a client onto a cheaper model, and it
    was rejected on the same ground D-455 gives for the surcharge itself: what a client PAYS
    is a term of their plan set by a founder, not a figure derived from our supplier cost. A
    derived discount would publish our margin in the one direction a client could arithmetic
    backwards, and `tests/llm_cost_model_test.py` pins that no function deciding a client's
    bill can be told which model ran. A cheaper model is a cheaper minute for US; the client
    keeps their plan's rate.

    **BOTH LEGS MUST BE DEARER, not their blend**, for `surchargeable_models_are_dearer()`'s
    original reason: a model cheaper on input and dearer on output is not a straightforward
    upgrade, and which way it lands depends on a conversation's shape rather than on a rate
    card. That is a founder's decision, not a predicate's, and this returns False so the
    default is the one that cannot overcharge.

    **TOTAL AND NEVER RAISING**, including on an identifier this repository no longer prices.
    A model read back off a historical `usage_events` row is exactly what `llm_inr_per_ktok`
    refuses, and a month that cannot be re-priced is not an acceptable answer for a statement.
    An unknown model is therefore NOT surcharged — the same client-favouring asymmetry the
    overage rung reader applies to a call with no stamped rung, and for the same reason: the
    absence of evidence is never evidence of the dearer thing.

    **PRICED FROM THE CATALOGUE REFERENCE, NOT FROM THE ATTESTATION.** Which models are
    upgrades is a property of the rate card a plan was written against, and it must not change
    because an operator entered an invoice figure this morning — that would silently
    re-classify what an account is billed for, which is the same frozen-baseline argument
    `BASE_RATE_LLM_MODEL` carries one paragraph up.
    """
    if not model or model == BASE_RATE_LLM_MODEL:
        return False
    spec = LLM_MODELS.get(model)
    base = LLM_MODELS.get(BASE_RATE_LLM_MODEL)
    if spec is None or base is None:
        return False
    return (
        spec.price.input_usd_per_mtok > base.price.input_usd_per_mtok
        and spec.price.output_usd_per_mtok > base.price.output_usd_per_mtok
    )


def llm_surcharge_applies(*, model: str | None, source: str | None) -> bool:
    """Does the plan's model surcharge apply to a minute metered with this stamp?

    Both halves of the ledger stamp are read, and each refuses on its own:

    * an unrecognised, absent or base-rate `model` is not an upgrade (see above). A row
      written before D-454 stamped the model carries neither key and bills as base, which
      is the same client-favouring asymmetry the overage rung reader applies to an
      unattributed call — the absence of evidence is never evidence of the dearer thing;
    * a `source` outside `CLIENT_CHOSEN_LLM_SOURCES` means the client did not choose it.

    **PRICED FROM THE STAMP, NEVER FROM `agents.llm_model`.** Both columns behind that
    stamp are editable from two screens in two realms, so reading them at invoice time
    would re-price every closed month the moment a client switched. The stamp is what
    `apps/workers/pipeline.py::_meter` writes for this exact reason.
    """
    return is_surchargeable_llm_model(model) and source in CLIENT_CHOSEN_LLM_SOURCES


def surchargeable_models_are_dearer() -> bool:
    """Is every model this surcharge WOULD apply to actually dearer than the base?

    **IT NO LONGER GUARDS THE SAME THING, AND SAYING SO IS THE POINT OF KEEPING IT.** It was
    written as a tripwire under a crude predicate: `is_surchargeable_llm_model` tested "not
    the base model", so this had to verify that no cheaper model had crept into the choosable
    set, and it was designed to FAIL the day one did. One did — `gemini-2.5-flash-lite` — and
    the fix was to correct the predicate rather than to widen this. So it is now a
    CONSISTENCY check between two statements of one rule: everything the predicate surcharges
    really is dearer on both legs. That is a weaker guarantee than it used to make and a
    stronger one about the code, and deleting it would remove the only place the two are
    compared.

    Stated over the reference card because that is what the predicate reads. A PREDICATE
    rather than an assert at import, for `every_selectable_model_is_priced`'s reason: a reader
    wants the invariant in words and `tests/llm_model_surcharge_test.py` wants a named failure.
    """
    base = LLM_MODELS[BASE_RATE_LLM_MODEL].price
    return all(
        LLM_MODELS[model].price.input_usd_per_mtok > base.input_usd_per_mtok
        and LLM_MODELS[model].price.output_usd_per_mtok > base.output_usd_per_mtok
        for model in PRICED_LLM_MODELS
        if is_surchargeable_llm_model(model)
    )


def llm_surcharge_billed_inr(*, minutes: Decimal, surcharge: Decimal | None) -> Decimal:
    """What a client is charged for `minutes` run on an upgraded model. ONE CALL'S WORTH.

    The exact sibling of `prepaid_billed_inr`, at the same quantum and for the same
    readers: this is a LEDGER-scale figure (`MONEY_Q`, the NUMERIC(12,4) storage scale of
    the columns it lands in) charged against ONE call's own minutes, so a client reading
    their wallet entry by entry sees a call charged for its own length.

    A whole MONTH's surcharge is `billing.service.priced_llm_surcharge`, which quantizes to
    PAISE once over the month's allocated minutes — the same two-quantum split
    `prepaid_billed_inr` and `calling_revenue_inr` already carry, with the same bounded
    residual between them that `calling_revenue_inr` measures and names.

    `None` is "this plan quotes no surcharge" and returns zero, which is also what a
    quoted surcharge of zero returns: a plan may legitimately give the upgrade away, and
    the DISTINCTION between the two is kept where it means something (on the plan row and
    on the screens that publish a rate), never in the amount.
    """
    if surcharge is None or minutes <= 0 or surcharge <= 0:
        return Decimal("0").quantize(MONEY_Q, rounding=ROUNDING)
    return (surcharge * minutes).quantize(MONEY_Q, rounding=ROUNDING)


__all__ = [
    "ASSUMED_SPEAKING_RATE",
    "BASE_RATE_LLM_MODEL",
    "CACHED_TOKENS_PER_UNIT",
    "CARTESIA_BEST_MARGINAL_COST_INR_PER_MIN",
    "CARTESIA_COST_FLOOR_INR_PER_MIN",
    "CARTESIA_CREDITS_PER_CHARACTER",
    "CARTESIA_MARGINAL_TTS_INR_PER_10K_CHARS",
    "CARTESIA_PLANS",
    "CARTESIA_PRO_PLAN",
    "CARTESIA_SCALE_OVERAGE_USD_PER_MILLION_CREDITS",
    "CARTESIA_STARTUP_PLAN",
    "CARTESIA_VENDOR_CREDITS_PER_AUDIO_MINUTE",
    "CARTESIA_VOLUME_LADDER_CALL_MINUTES",
    "CLIENT_BILLED_SECONDS_SQL",
    "CLIENT_CHOSEN_LLM_SOURCES",
    "CLIENT_PULSE_EFFECTIVE_FROM",
    "CLIENT_PULSE_SECONDS",
    "COST_FLOOR_REFERENCE_CALL_MINUTES",
    "ENGINE_PLATFORM_FEE_INR_PER_MIN",
    "ENGINE_PLATFORM_FEE_USD_PER_MIN",
    "ENGINE_REPORTS_TTS_MODEL",
    "ENGINE_RESERVED_INSTANCE_USD_PER_MIN",
    "ENGINE_TTS_MODEL_GENERATION_VERIFIED",
    "INR_PRICED_LLMS",
    "LEDGER_RATE_ERROR_BUDGET",
    "MIN_GROSS_MARGIN",
    "MONEY_Q",
    "OWN_MODEL_FLOOR_CALL_MINUTES",
    "PLANNING_USD_INR",
    "PREMIUM_VOICE_TIER",
    "PREPAID_TIERS",
    "PRICED_LLM_MODELS",
    "REFERENCE_CALL",
    "ROUNDING",
    "SARVAM_LLM_INR_PER_MTOK",
    "SARVAM_LLM_PRICE_READ_ON",
    "SARVAM_LLM_PRICE_SOURCE",
    "SARVAM_PRICED_LLM",
    "SELF_SERVE_COST_FLOOR_INR_PER_MIN",
    "STT_INR_PER_HOUR",
    "THINNEST_BAND_INR_PER_MIN",
    "THINNEST_OWN_VOICE_AND_MODEL_INR_PER_MIN",
    "THINNEST_OWN_VOICE_INR_PER_MIN",
    "THINNEST_PREMIUM_BAND_INR_PER_MIN",
    "THINNEST_STUDIO_BAND_INR_PER_MIN",
    "TTS_ASSUMED_CHARS_PER_CALL_MINUTE",
    "TTS_INR_PER_10K_CHARS",
    "VALUE_VOICE_TIER",
    "VOICE_TIERS",
    "VOICE_TIER_LABELS",
    "CartesiaPlan",
    "ClearCostFloor",
    "CommittedPlanMargin",
    "FloorInputs",
    "InrLlmPriceAttestation",
    "InrLlmPriceAttestationReader",
    "LlmPriceAttestation",
    "LlmPriceAttestationReader",
    "RateMargin",
    "SpeakingRateBasis",
    "VoiceTier",
    "assert_rate_is_meterable",
    "assumed_speaking_rate",
    "attested_inr_llm_prices",
    "attested_llm_prices",
    "billed_llm_name",
    "cached_input_inr_per_unit",
    "cached_input_rate_exact",
    "cartesia_best_marginal_cost_inr_per_min",
    "cartesia_cheapest_plan",
    "cartesia_cheapest_plan_for_characters",
    "cartesia_cost_floor_inr_per_min_at",
    "cartesia_cost_inr_per_call_minute",
    "cartesia_envelope_stable_call_minutes",
    "cartesia_measured_cost_inr_per_call_minute",
    "cartesia_plan_crossover_call_minutes",
    "cartesia_plan_marginal_cost_inr_per_min",
    "cartesia_rung_breakeven_call_minutes",
    "cartesia_tts_inr_per_call_minute",
    "clear_cost_floor_at",
    "clear_cost_floor_inr_per_min_at",
    "client_billed_minutes",
    "client_billed_seconds",
    "committed_plan_margin",
    "cost_floor_inr_per_min",
    "ex_tts_cost_inr_per_min_at",
    "gateway_fee_inr_per_min",
    "gross_margin_ratio",
    "inr_llm_inr_per_ktok",
    "install_inr_llm_price_attestations",
    "install_llm_price_attestations",
    "is_surchargeable_llm_model",
    "ledger_rate_error",
    "llm_cost_inr_per_minute",
    "llm_inr_per_ktok",
    "llm_price_is_billable",
    "llm_reference_inr_per_ktok",
    "llm_surcharge_applies",
    "llm_surcharge_billed_inr",
    "own_model_floor_inr_per_min",
    "own_model_reference_inr_per_ktok",
    "prepaid_billed_inr",
    "pulsed_seconds",
    "rate_is_meterable",
    "rate_margin",
    "sarvam_llm_reference_inr_per_ktok",
    "stored_voice_tier",
    "stt_rate_inr_per_minute",
    "studio_breakeven_call_minutes",
    "studio_cost_inr_per_min_at_volume",
    "studio_minute_inr_per_min",
    "studio_month_cartesia_bill_inr",
    "studio_tts_inr_per_min",
    "surchargeable_models_are_dearer",
    "tts_inr_per_call_minute",
    "usd_mtok_to_inr_ktok_exact",
    "value_rung_tts_inr_per_char",
    "voice_tier_label",
]
