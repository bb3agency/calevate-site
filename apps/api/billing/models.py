"""Billing & metering (DATA-MODEL §8). Money = NUMERIC(12,4) INR, never floats
(hard rule 7). usage_events is INSERT-only — the immutability trigger ships in the
same migration; fixes are compensating entries."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from apps.api.db.base import Base, PKMixin, TimestampMixin

# NO `PLAN_TIERS` HERE. It was declared in this file too — the identical three-tuple, three
# hundred lines from the one in `tenancy/models.py` that the `plan_tier` CHECK is built
# from — and NOTHING imported it (D-192, `grep -rn PLAN_TIERS apps packages tests scripts`).
# Two spellings of one enum is a defect while they still agree, and this copy was the one
# that could drift silently because no constraint and no test read it. The column lives on
# `organizations`, so its vocabulary lives with that model; billing reads the tier off the
# row like everything else.
#
# D-34 runs BOTH motions on ONE product: a self-serve org is the same `organizations` row as
# a managed one, distinguished by that column, so nothing forks.
# `bonus` (added for credit packs) is credit we FUND, not money that arrived: a volume
# bonus granted on a prepaid pack (`billing/credit_packs.py`). It is a distinct reason
# rather than a second `topup` because `service.PAYMENT_REF_SQL`/reconciliation treats every
# `topup` row as part of a bank transfer, and a promotional grant is not one — folding it
# into `topup` would make the wallet claim a bank moved more than it did. It carries the
# payment id it was earned on as its `ref` (idempotent, `ux_credit_ledger_bonus_ref`).
# `grant` (D-535) is credit the FOUNDER GAVE, out of nothing — goodwill, an apology, a
# pilot we decided to fund — and it is a sixth reason rather than a sixth meaning for one
# of the five above. Each of the alternatives was rejected for a reason worth keeping:
#
#   * `topup` would make the wallet claim a bank moved money it did not. That is the exact
#     lie D-39 refused when it declined to seed opening balances, and `service
#     .PAYMENT_REF_SQL` would then fold a grant into a bank transfer's reconciliation line.
#   * `adjustment` is a COMPENSATING entry: it must name a wrong row and is bounded by that
#     row's magnitude (`CorrectableEntry.compensating_delta`). A grant corrects nothing, so
#     it has no entry to name and no ceiling to inherit.
#   * `bonus` is credit we fund too, but it is EARNED ON A PAYMENT — keyed by the payment id
#     (`ux_credit_ledger_bonus_ref`) and CLAWED BACK when that payment is refunded
#     (`payments.credit_refund`). A goodwill grant must survive the refund of an unrelated
#     payment, so sharing the reason would make it reversible by an event it has nothing to
#     do with.
#
# Idempotent on an operator-supplied reference (`ux_credit_ledger_grant_ref`, migration
# a71f3c9e5d84), the shape `topup` already uses — a grant has no natural external key, so
# the console mints one per form and a second click converges instead of granting twice.
CREDIT_REASONS = ("topup", "usage", "adjustment", "refund", "bonus", "grant")

#: The reasons that put credit on a wallet WITHOUT a client paying for it (D-535). Named
#: once because two surfaces publish the split — the operator's wallet read and the
#: client's own statement — and "bought" versus "given" answered two different ways on two
#: screens is the drift a client notices before we do. `bonus` belongs here and not with
#: `topup`: it is a promotional grant WE fund, so counting it as revenue would inflate the
#: same margin figure a goodwill grant would.
GRANTED_CREDIT_REASONS = ("grant", "bonus")

#: The reasons that put credit on a wallet BECAUSE MONEY ARRIVED. Exactly one today, and
#: spelled as a tuple rather than a literal so the two sets are read the same way and a
#: seventh reason has to be argued into one of them.
PAID_CREDIT_REASONS = ("topup",)

# The DASHBOARD-AI units (D-127 G-3, migration e1a7c93d5b02). Their own unit types
# rather than a second meaning for the call-leg ones, and the reason is arithmetic
# rather than tidiness: `llm_tok_out` is written by `apps/workers/pipeline.py::_meter`
# as `qty = 1` meaning "one call's LLM leg" priced at the whole leg cost, because the
# engine bills legs with no token count (TRD §5). Metering real tokens into that column
# would put two units in one column and quietly change what `billing/service.py`'s cost
# sums mean. `llm_tok_in` was the other candidate and is worse: it has no writer at all,
# so it carries no meaning to preserve AND its emptiness is a live finding (PLAN Part 18
# owns it) that a new writer would erase without fixing.
#
# **`ktok`, NOT `tok`, and that is a MONEY decision, not a naming one.** `unit_cost_paid`
# is NUMERIC(12,4) and every reader multiplies it by `qty`, so the smallest non-zero
# price this ledger can express is ₹0.0001 per unit of qty. `gpt-4o-mini` input is $0.15
# per 1M tokens — ₹0.00001425 a token at ₹95/USD — which stores as 0.0000, so a
# per-TOKEN qty would meter the input leg of every dashboard assist at exactly zero
# rupees. The OUTPUT leg is the one worth spelling out because it looks survivable and is
# not: ₹0.000057 a token stores as 0.0001, which is not zero and is the price WRONG BY
# 75% — over-stated here rather than discarded, which is no better on a ledger. Per
# THOUSAND tokens the two are ₹0.0143 and ₹0.0570, which the column holds with digits to
# spare. What the ₹0.0001/1k quantum costs is stated where it lands: it bounds the error
# on OUR OWN absorbed cost at 0.7% of the input rung, and no client-visible rupee is ever
# derived from it — past the quota a client is charged a FIXED block
# (`billing/ai_quota.py`), never a token count.
#
# THE FIGURES ABOVE HAVE MOVED THREE TIMES AND D-410 REVERSED THEIR DIRECTION. They were
# 3.1 Flash-Lite's ($0.25/$1.50, 30% wrong on the output leg), then `gemini-2.5-flash`'s
# ($0.30/$2.50, 16%) — and the note here read "the argument for counting in thousands gets
# weaker as the output price RISES". Azure OpenAI is cheaper, so the argument got stronger
# again: 74% on `gpt-4o-mini` and 31% on `gpt-4.1-mini`, whose $0.40/$1.60 is the dearest
# of the two models `azure_openai_model` selects between. The claim to re-argue rather than
# re-state, the day it comes due, is unchanged — a model whose output rounds to within a
# few percent of its per-token price would make this paragraph wrong. The prices themselves
# live in ONE place, `billing/rates.py::llm_inr_per_ktok(model)`, with their source;
# `tests/ai_quota_test.py` holds this paragraph to the arithmetic ON BOTH MODELS.
#
# `ai_assist_10ktok_cached_in` (D-816) is the share of an assist's input the provider served
# from its prompt cache, priced at the attested cached rung and counted per TEN thousand
# tokens (`rates.CACHED_TOKENS_PER_UNIT` argues the quantum). It is written only when the
# provider reported a cached count AND an operator attested a cached rung; the
# `ai_assist_ktok_in` row then carries only the uncached remainder, so input tokens are
# `ai_assist_ktok_in * 1000 + ai_assist_10ktok_cached_in * 10000` and never counted twice.
AI_ASSIST_CACHED_UNIT_TYPE = "ai_assist_10ktok_cached_in"
AI_ASSIST_UNIT_TYPES = ("ai_assist_ktok_in", "ai_assist_ktok_out", "ai_assist_10ktok_cached_in")

#: WHICH `usage_events.meta.feature` NAMES ARE THE COST OF A CLIENT UPLOADING KNOWLEDGE
#: (D-608). The founder's requirement is one sentence — *"this cost of uploading knowledge
#: should be shown as a separate column"* — and this tuple is the whole of what "this cost"
#: means, in the only ledger that has it.
#:
#: **IT IS A SUBSET OF THE AI-ASSIST ROWS, NOT A NEW UNIT TYPE, AND THAT IS THE DESIGN.** All
#: five features already write `ai_assist_ktok_*` rows under `record_ai_assist_usage`, all
#: five already draw on the SAME monthly AI allowance the dashboard assistant draws on, and
#: the founder's answer to "should uploads have their own budget" was no. So this is a LENS
#: over rows that already exist — a `FILTER (WHERE meta->>'feature' = ANY(...))` on the one
#: query that reads them — and not a second meter, a second unit type or a second ceiling.
#: Adding any of those would have meant a migration, a second idempotency key and a second
#: number that could disagree with the first about a month.
#:
#: **WHY THESE FIVE AND NOT THE SEARCH ONES.** The line is WHO CAUSED THE SPEND, which is
#: the line every one of these feature names was split along in the first place (see each
#: constant's own docstring). These five are bought because a client PUT KNOWLEDGE IN: the
#: English gloss beside a Telugu chunk, the OCR pass over a photographed price list, the
#: pgvector row for the dashboard's own search, the vectors of the retired in-call knowledge pack
#: (rows from before D-763), and the document written into the managed retrieval box.
#: `kb_search_embedding`,
#: `call_search_embedding` and `lead_search_embedding` are bought because somebody ASKED A
#: QUESTION, which is ordinary AI use and belongs in the other column. `caller_embed` and
#: `admin_copilot` are on the PLATFORM's ledger (`platform_ai_usage`) and never reach this
#: table at all.
#:
#: SPELLED HERE, IN THE LEAF THAT HOLDS THE LEDGER'S VOCABULARY, rather than imported from
#: the five modules that define them: those modules import `billing/ai_quota`, which reads
#: this, so an import would be a cycle. `tests/kb_spend_column_test.py` asserts this tuple
#: equals the five constants' values, so a rename is a red test rather than a column that
#: silently reads zero — the registry-plus-check shape hard rule 4 uses for the same reason.
KB_INGESTION_FEATURES = (
    "kb_gloss",
    "kb_ocr",
    "kb_embed",
    "kb_pack_embed",
    "supermemory_ingest",
)

#: AI features that are FREE to the account (D-694): metered on this ledger at our cost —
#: the platform brake and the assistant's daily fair-use cap read these rows — but never
#: counted against the monthly AI allowance, so they can never put a client at a ceiling
#: or in front of an overage purchase. Spelled here for `KB_INGESTION_FEATURES`' import-cycle
#: reason; `copilot/fair_use_test.py` pins it to `crm/assist.ASSIST_FEATURE_COPILOT`.
FREE_ASSIST_FEATURES = ("copilot",)

#: The Sarvam standby answering because a client's main model failed (founder, 10 Oct 2026:
#: "we absorb it"). Recorded on this ledger at its true cost — the platform brake and the
#: spend board read it — and never counted against the client's monthly AI allowance or the
#: assistant's fair-use cap. `meta.standby_for` names the surface it stood in for.
ASSIST_FEATURE_STANDBY = "assist_standby"
#: A paid turn that ANSWERED but whose answer the client did not get: unusable after the
#: repair, truncated, or cut off when its leg died (founder, 18 Oct 2026: "our cost").
#: Recorded at its own model, never counted against the client's monthly AI allowance or the
#: assistant's fair-use cap. `meta.unused_for` names the surface it was spent for.
ASSIST_FEATURE_UNUSED = "assist_unused"
#: The first post-call extraction pass (Sarvam): part of serving the call, so absorbed too.
ASSIST_FEATURE_CALL_EXTRACTION = "call_extraction"
#: The after-call language pass (`workers/call_language`): English for each turn and the
#: summary in the call's language. Part of serving the call, so absorbed like extraction.
ASSIST_FEATURE_CALL_LANGUAGE = "call_language"
#: The same pass when an owner presses "Try again" on a call whose English failed
#: (`workers/call_translation`). A person asked for it, so it is dashboard AI and counts
#: against the monthly allowance: deliberately NOT in `ABSORBED_ASSIST_FEATURES`.
ASSIST_FEATURE_CALL_TRANSLATION = "call_translation"
#: Where a call got to against its step outcomes (`workers/step_progress`), read from the
#: transcript after every call on a campaign or inbound line: part of serving the call, so
#: absorbed like the language pass.
ASSIST_FEATURE_STEP_PROGRESS = "call_step_progress"
#: The one AI draft of a custom business's lead fields (founder decision 15): part of
#: setting the account up, drafted once ever, so absorbed too.
ASSIST_FEATURE_LEAD_FIELDS = "lead_fields_draft"
#: The one AI suggestion of a business type for an account given one by default (D-722):
#: part of setting the account up, so absorbed too.
ASSIST_FEATURE_BUSINESS_TYPE = "business_type_suggestion"
#: The account's business-tailored examples and suggestions (D-827), written by AI from the
#: business's details. Counts against the monthly AI allowance at the tokens it used.
ASSIST_FEATURE_BUSINESS_COPY = "business_copy"
#: The same run when it is ours to pay for (D-827): a trial account's first generation at
#: signup, and a refresh an operator asked for.
ASSIST_FEATURE_BUSINESS_COPY_ABSORBED = "business_copy_absorbed"
#: The one AI draft of an agent's call outcomes (D-836), billed as the D-827 copy is: against
#: the monthly allowance at the tokens it used...
ASSIST_FEATURE_BUSINESS_OUTCOMES = "business_outcomes_draft"
#: ...and ours on a trial account.
ASSIST_FEATURE_BUSINESS_OUTCOMES_ABSORBED = "business_outcomes_draft_absorbed"
#: A pass suggesting changes to an agent's lead details (D-889), billed as the outcomes draft
#: is: against the monthly allowance at the tokens it used...
ASSIST_FEATURE_FIELD_SUGGESTIONS = "lead_detail_suggestions"
#: ...and ours on a trial account.
ASSIST_FEATURE_FIELD_SUGGESTIONS_ABSORBED = "lead_detail_suggestions_absorbed"
#: A pass judging whether an agent's callers follow along on their phone (founder, 5 Nov
#: 2026), billed as the lead-detail suggestions are: against the monthly allowance...
ASSIST_FEATURE_CALLER_HELP = "caller_help_suggestion"
#: ...and ours on a trial account.
ASSIST_FEATURE_CALLER_HELP_ABSORBED = "caller_help_suggestion_absorbed"
#: "Meet your agent" (D-855): choosing the follow-up questions and writing the first agent's
#: script from the owner's brief. Part of setting the account up, bounded per account
#: (`first_run/models.MAX_QUESTION_RUNS`, `MAX_BUILD_RUNS`), so absorbed like the lead fields.
ASSIST_FEATURE_FIRST_RUN = "first_run_setup"
#: Pip's daily memory distillation (`workers/copilot_memory`): background spend no client
#: action triggers, so ours (D-982, founder, 10 Nov 2026), absorbed like the first run.
ASSIST_FEATURE_COPILOT_MEMORY = "copilot_memory_distillation"
#: Pip's weekly paragraph about an account's week (`workers/weekly_summary`): background spend
#: no client action triggers, so ours, absorbed like the memory distillation.
ASSIST_FEATURE_WEEKLY_SUMMARY = "weekly_summary"
#: Features whose cost is OURS: excluded from the allowance like `FREE_ASSIST_FEATURES`, and
#: unlike them not counted by the fair-use cap, which limits what a person asks for.
ABSORBED_ASSIST_FEATURES = (
    ASSIST_FEATURE_STANDBY,
    ASSIST_FEATURE_UNUSED,
    ASSIST_FEATURE_CALL_EXTRACTION,
    ASSIST_FEATURE_CALL_LANGUAGE,
    ASSIST_FEATURE_STEP_PROGRESS,
    ASSIST_FEATURE_LEAD_FIELDS,
    ASSIST_FEATURE_BUSINESS_TYPE,
    ASSIST_FEATURE_BUSINESS_COPY_ABSORBED,
    ASSIST_FEATURE_BUSINESS_OUTCOMES_ABSORBED,
    ASSIST_FEATURE_FIELD_SUGGESTIONS_ABSORBED,
    ASSIST_FEATURE_CALLER_HELP_ABSORBED,
    ASSIST_FEATURE_FIRST_RUN,
    ASSIST_FEATURE_COPILOT_MEMORY,
    ASSIST_FEATURE_WEEKLY_SUMMARY,
)

# WHO PAYS FOR A ROW OF THIS UNIT — the one question every reader of `usage_events` has
# to answer, and until now the only place it was answered was a NEGATIVE predicate in
# `billing/service.py` (`_NOT_AI_UNITS`). Negative is the safe DIRECTION — a unit added
# tomorrow lands in the client's own cost rather than vanishing out of it, and a client
# under-charged is recoverable where a client over-charged is a dispute — but it is
# also silent: the author of the eleventh unit type never has to decide, and the default
# they get by saying nothing may be the wrong one for what they added.
#
# So the enum is DERIVED from the classification instead of the classification being
# derived from the enum. There is no longer a place to add a unit type without saying
# which side of the money it falls on, which is the whole of the guarantee — an
# `assert` further down the file would only have said so after the fact.
#
# Order is preserved exactly as it was: `UNIT_TYPES` is rendered verbatim into
# `ck_usage_events_unit_type_enum`, and reordering it would make every autogenerate diff
# propose rewriting a CHECK constraint for nothing.

#: Units a CLIENT is billed for and sees in their own spend, margin and invoice.
CLIENT_BILLED_UNIT_TYPES = (
    "telephony_s",
    # DEPRECATED FOR NEW ROWS (D-638): nothing writes `stt_s` any more, and it stays in the
    # CHECK because `usage_events` is append-only and every row already written carries it.
    # Readers sum `qty * unit_cost_paid` per row, so a month holding both STT units adds up
    # correctly without knowing either name.
    "stt_s",
    # **SPEECH-TO-TEXT PER MINUTE, and the unit is a money decision (D-638).** The Saaras
    # card is ₹30/hour (`billing/rates.STT_INR_PER_HOUR`), i.e. ₹0.008333… a second, which
    # NUMERIC(12,4) stores as 0.0083 and meters our STT cost 0.4% light on every call — the
    # `tts_kchars` trap one leg over. Per minute it is ₹0.5000 exactly. Minutes and not a
    # larger unit because `qty` is NUMERIC(14,4) too: an hour-denominated `qty` would round
    # away up to 0.18s per call, a minute-denominated one at most 0.003s. It matches
    # `platform_min` and TRD §10.1's own ₹/min spelling of the rate.
    # No longer written since D-763 (the former owned runtime was its writer); kept for the
    # rows already on the append-only ledger.
    "stt_min",
    "tts_chars",
    # **THOUSANDS OF CHARACTERS, AND `kchars` RATHER THAN `chars` FOR `ktok`'s REASON
    # (D-547).** `tts_chars` is the row the ENGINE's synthesizer figure lands on: the
    # engine reports a leg cost with no character count, so that row carries `qty = 1` and
    # the whole leg. A BYOK Cartesia call has no such figure — Bolna charges nothing for a
    # component you bring your own key for (plan ADDENDUM 3 §3.5) — so its cost is the
    # operator-attested plan rate (`ops/model_pricing.TtsPriceAttestation`) times the
    # characters OUR transcript says the agent spoke, which is a real count and belongs in
    # `qty`.
    #
    # Per THOUSAND because `unit_cost_paid` is NUMERIC(12,4) and every reader multiplies
    # it by `qty`: the attested Startup-plan rate is ₹3.4496 per 1,000 characters, i.e.
    # ₹0.0034496 each, which stores as 0.0034 and meters our own TTS cost **1.4% light on
    # every Cartesia call** — the identical trap the `ai_assist_ktok_*` paragraph above
    # was written for, at the identical column. Per thousand the same figure stores as
    # 3.4496 exactly, with digits to spare.
    #
    # It is a SECOND unit type rather than a re-interpretation of `tts_chars` because the
    # two are different measurements — a vendor's leg charge and our own character count —
    # and a `qty` whose unit depends on which voice spoke is a column no reader can sum.
    # Plan §3.5 said to put the count on `tts_chars`; this is that decision with the
    # quantum arithmetic done, and the departure is recorded here rather than silently.
    "tts_kchars",
    "llm_tok_in",
    "llm_tok_out",
    # Our own model's tokens on a call that answered on our Google key (D-764),
    # per thousand (D-592, migration a3f1c6e82d47, first written by the former owned
    # runtime). `workers/pipeline._own_model_rows` writes them.
    "llm_ktok_in",
    "llm_ktok_out",
    "platform_min",
    "number_rental",
    "other",
    # The share of that call's input Google served from its prompt cache, at the attested
    # cached rung, per TEN thousand tokens for `ai_assist_10ktok_cached_in`'s quantum reason
    # (D-817, migration c8a3f5e19b62). Written only when the engine reported a cached count
    # AND a rung is attested; `llm_ktok_in` then carries only the uncached remainder, so a
    # call's input is `llm_ktok_in * 1000 + llm_10ktok_cached_in * 10000`.
    "llm_10ktok_cached_in",
)

#: The cached-input unit of a call on our own model (D-817).
LLM_CACHED_UNIT_TYPE = "llm_10ktok_cached_in"

#: Units WHYB VOICE absorbs (D-127 G-3): metered per tenant so "which client is expensive"
#: stays a query, and excluded from every client-facing rupee figure.
#:
#: `ai_stt_min` is speech-to-text WE run for the console rather than for a call (the teach
#: box's voice note): per minute of audio at the Saaras card, `stt_min`'s quantum reason
#: (founder, 11 Oct 2026: WHYB Voice absorbs it, never charged, never against the allowance).
#: Its own unit and not `stt_min`, which is a call's leg and client-billed.
AI_STT_UNIT_TYPE = "ai_stt_min"
#: Spelled out rather than built from the two names above: `service._NOT_AI_UNITS` splices
#: it into SQL, and `scripts/check_raw_sql` traces a splice only to literals.
#: `forwarding_test_min`: the minutes of the call we place to check a client's forwarding
#: (D-746), both our outbound legs and the forwarded arrival on the client's number.
FORWARDING_TEST_UNIT_TYPE = "forwarding_test_min"
#: `whatsapp_msg`: one WhatsApp WHYB Voice sends from its own business account to a caller
#: (the "save our number" message, D-746). Its own unit, so a message is never a minute.
WHATSAPP_MESSAGE_UNIT_TYPE = "whatsapp_msg"
PLATFORM_ABSORBED_UNIT_TYPES = (
    "ai_assist_ktok_in",
    "ai_assist_ktok_out",
    "ai_stt_min",
    "forwarding_test_min",
    "whatsapp_msg",
    "ai_assist_10ktok_cached_in",
)


def assert_units_are_disjoint(billed: tuple[str, ...], absorbed: tuple[str, ...]) -> None:
    """A unit type may be billed to a client OR absorbed by us, never both.

    Both lists would put it in the CHECK constraint twice, and — the half that costs
    money — `_tier_totals`'s split would count it on both sides of the margin.

    A FUNCTION rather than the `if` that used to sit here at module scope. That `if` was
    unreachable while the two tuples are disjoint, so it could only be written with a
    coverage-exclusion comment — and the ratchet counts an excluded unit AS uncovered,
    precisely so that suppressing a branch is not a way to stop owning it (D-29). The
    rule is the same either way; what changes is that a test can now hand it a colliding
    pair and watch it raise, on a `ledgers-and-money` surface whose budget is 1 and where
    an unproved guard is worth very little.

    (This paragraph does not spell that comment out, and that is not squeamishness:
    `coverage`'s `exclude_lines` is a regex over SOURCE LINES and does not care that it
    is reading a docstring, so naming the marker here excluded this very function and
    put the ratchet back where it started — the same trap `check_model_residency` hit
    when its docstring named the hosts it bans, and the reason that guard parses an AST
    rather than grepping.)

    Raised rather than asserted: `python -O` strips an assert, and this one is a money
    boundary. Still called at import, so a bad edit fails the process rather than the
    first invoice of the month.
    """
    both = sorted(set(billed) & set(absorbed))
    if both:
        raise RuntimeError(f"a usage unit type is both client-billed and platform-absorbed: {both}")


UNIT_TYPES = (*CLIENT_BILLED_UNIT_TYPES, *PLATFORM_ABSORBED_UNIT_TYPES)

assert_units_are_disjoint(CLIENT_BILLED_UNIT_TYPES, PLATFORM_ABSORBED_UNIT_TYPES)

MONEY = Numeric(12, 4)

#: `ux_credit_ledger_tenant_reason_ref`'s partial bound (migration f9c2b41a8e57,
#: `scripts.reconcile_credit_ledger.LEDGER_UNIQUE_INDEX_CUTOFF`), as SQL. A lookup by
#: `(tenant_id, reason, ref)` must repeat it or the planner cannot use the key and reads
#: every ledger row of the tenant instead.
LEDGER_KEY_SINCE_SQL = "TIMESTAMPTZ '2026-08-11 08:07:00+00'"


class UsageEvent(PKMixin, Base):
    """Append-only ledger. Records OUR cost (unit_cost_paid) next to billable qty —
    per-client margin is a query (D-12). Maps 1:1 onto Get Call's cost.breakdown.

    TWO KINDS OF ROW, TWO DISJOINT UNIQUE KEYS, AND THE DISJOINTNESS IS THE DESIGN.

    A CALL row carries `call_id` and no `ref`; a DASHBOARD-AI row carries `ref` and no
    `call_id`. `ux_usage_events_tenant_call_unit` (migration b8d3f47c2a19) is partial on
    `call_id IS NOT NULL` and `ux_usage_events_tenant_unit_ref` (migration e1a7c93d5b02)
    is partial on `ref IS NOT NULL AND call_id IS NULL`, so **no row is in both indexes
    and no row is in neither by accident** — which is what stops the second key from
    shadowing the first and stops an AI row from colliding with a call row that happens
    to share a unit type. It is also why the AI writer could not simply be added to the
    older index's `unit_type IN (...)` list: that index's leading key is `call_id`, and
    a row with a NULL there is not "unprotected", it is EXCLUDED by predicate — every
    duplicate would have been legal and invisible.
    """

    __tablename__ = "usage_events"
    __table_args__ = (
        CheckConstraint(f"unit_type IN {UNIT_TYPES!r}", name="unit_type_enum"),
        # Declared here so autogenerate does not propose dropping it; CREATEd
        # CONCURRENTLY by migration e1a7c93d5b02, which is the source of truth for its
        # predicate. The predicate is repeated VERBATIM by the writer's `ON CONFLICT`
        # as an index_predicate — Postgres will not infer a partial index otherwise
        # (postgresql.org/docs/16/sql-insert.html, "unique index inference").
        Index(
            "ux_usage_events_tenant_unit_ref",
            "tenant_id",
            "unit_type",
            "ref",
            unique=True,
            postgresql_where=text("ref IS NOT NULL AND call_id IS NULL"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    call_id: Mapped[UUID | None] = mapped_column(ForeignKey("calls.id", ondelete="RESTRICT"))
    unit_type: Mapped[str] = mapped_column(String, nullable=False)
    qty: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    unit_cost_paid: Mapped[Decimal | None] = mapped_column(MONEY)
    # THE IDEMPOTENCY KEY for a row that has no call to be keyed by, and it is minted by
    # the SERVER, once per attempt (`billing/ai_quota.py::new_assist_ref`). The partial
    # unique index above makes a second write of the same attempt a no-op in the DATABASE
    # rather than in a reader's `if` — the same doctrine
    # `ux_one_time_charges_tenant_kind_ref` states.
    #
    # This note used to read "the caller mints one `ref` per request and re-sends it",
    # meaning a browser could supply it so that a double-click deduped. That is a hole
    # rather than a feature: no-op-on-duplicate means NOT METERED, so a caller that
    # chooses its own key can spend WHYB Voice's AI credential without moving its quota or
    # the platform brake. Double-click protection belongs at the endpoint and BEFORE the
    # model runs; deduping after the provider is paid hides the spend, it does not save
    # it. `ASSIST_REF_PREFIX` enforces the shape so the ambiguity is not re-readable.
    #
    # NULL on every call row, deliberately: a call already has a stronger key
    # (`call_id`), and a second one would be two ways to say one thing.
    ref: Mapped[str | None] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    meta: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class CallMeteringRefusal(PKMixin, Base):
    """A leg of one call that could NOT be honestly priced, recorded rather than zeroed.

    **WHY THIS TABLE EXISTS AT ALL.** `usage_events` is append-only and hard rule 7 requires
    a real cost on every row, so a leg whose quantity or price could not be read has no
    honest representation there: a `qty` of zero meters real spend as free, and a row left
    out entirely is indistinguishable from a call that had no such leg. Before this table
    the only record of the difference was a log line — which is not queryable, not
    tenant-scoped, and gone when the container is. `admin/health.py::calls_unmetered` already
    STOPS the board for a completed call with no usage rows; this is what tells an operator
    WHICH leg and WHAT to do about it.

    **NO LONGER WRITTEN OR READ.** Its writer was the former owned runtime's metering; the
    margin panel counts unpriced usage rows instead (D-840), and the
    table is kept until it is dropped (hard rule 8).

    **APPEND-ONLY** (`db/registry.APPEND_ONLY_TABLES`). A refusal is evidence about ONE
    settlement attempt at ONE instant. A later attempt that succeeds writes `usage_events`
    rows; it does not edit the record of the attempt that failed, because "this call was
    unmetered for six weeks" is a fact somebody may need after the invoice is out.

    **NO PII** (hard rule 6), and the schema is what guarantees it rather than the writer's
    manners: every column is an id, a machine code, or prose THIS REPOSITORY authored.
    There is no column a transcript, a phone number or a vendor payload could be
    put in, so
    there is nothing here for a DPDP erasure to reach. `call_id` is `ON DELETE RESTRICT`
    exactly as `usage_events.call_id` is: an append-only row a cascade can delete is not
    append-only, which is the rule `scripts/check_ledger_immutability.py` enforces.
    """

    __tablename__ = "call_metering_refusals"

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    call_id: Mapped[UUID] = mapped_column(
        ForeignKey("calls.id", ondelete="RESTRICT"), nullable=False
    )
    #: Which leg could not be priced. A plain `String` and not an enum column.
    leg: Mapped[str] = mapped_column(String, nullable=False)
    #: The stable machine code (`meter_carrier_cdr_missing`, `meter_rate_refused`, ...).
    #: What an operator filters on and what a future alert rule would key off.
    code: Mapped[str] = mapped_column(String, nullable=False)
    #: What happened, and what to do about it — both in the words `meter.py` authored, both
    #: aimed at an OPERATOR rather than a client, who never sees this and could do nothing
    #: about it. Stored rather than re-derived from `code` so the row stays readable after
    #: the prose in `meter.py` is improved.
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    remediation: Mapped[str] = mapped_column(Text, nullable=False)
    #: When the SETTLEMENT was attempted, which is not when the row was inserted: a
    #: re-settlement driven from a reconciliation carries the instant it priced against, and
    #: `created_at` keeps the clerical fact separate from the metering one — the same split
    #: `usage_events` makes between `occurred_at` and `created_at`.
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class Plan(PKMixin, TimestampMixin, Base):
    __tablename__ = "plans"

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    setup_fee: Mapped[Decimal | None] = mapped_column(MONEY)
    monthly_fee: Mapped[Decimal | None] = mapped_column(MONEY)
    included_min: Mapped[int | None] = mapped_column(Integer)
    overage_rate: Mapped[Decimal | None] = mapped_column(MONEY)
    # THE PLAN'S SECOND OVERAGE-RATE SLOT, paired with `overage_rate` above. A founder
    # PRICING LEVER, not a voice quality: nothing about which voice spoke is involved in
    # choosing it, and `billing/service.py`'s rung constants, `apps/workers/pipeline.py`
    # beside the `meta.tts_tier` stamp and `agents/voices.py` all say so.
    #
    # **NULL means "this plan quotes no separate second rate" — bill everything at
    # `overage_rate`.** That is every plan row that existed before migration
    # b1d5c8e73f04, so the column changed no client's bill on the day it landed. It is
    # NOT "the second rate is zero": a rate of zero is free minutes, and an unset rate is
    # a plan that never quoted a second one at all.
    #
    # No default is supplied and none should be guessed. TRD §10.1's cost bands are
    # explicitly unmeasured (the chars-per-minute ratio and the platform fee are both
    # pilot gates), so a retail number derived from them would be invention wearing a
    # citation. What goes here is a founder decision.
    overage_rate_second: Mapped[Decimal | None] = mapped_column(MONEY)
    # ⚠ DEPRECATED, STEP 1 OF TWO (hard rule 8, migration c72b9e40af15). This is the
    # column `overage_rate_second` replaces; its name claimed a voice-quality tier that
    # never chose it. It is STILL WRITTEN — `billing/terms.py::record_terms` inserts the
    # operator's figure into both — and still read as the fallback half of
    # `billing/plans.py::OVERAGE_RATE_SECOND_SQL`, so a row written by a process that
    # has not been redeployed yet still prices correctly. STEP 2 drops it; dropping it in
    # the release that stopped writing it is what hard rule 8 forbids.
    #
    # Declared here rather than deleted from the model because `scripts/
    # check_metadata_columns.py` compares `Base.metadata` against the live schema BOTH
    # WAYS: a live column absent from its model is `--autogenerate` proposing a DROP in a
    # diff a human is asked to skim.
    overage_rate_value: Mapped[Decimal | None] = mapped_column(MONEY)
    # WHAT A CLIENT PAYS, PER MINUTE, FOR CHOOSING A DEARER LANGUAGE MODEL (D-455,
    # migration e4a91c6b02d7). D-454 gave them the choice; this is the only place billing
    # can put a price on it. `billing/rates.py::llm_surcharge_applies` decides WHICH
    # minutes carry it, from the ledger's own `meta.llm_model` / `meta.llm_model_source`
    # stamp and never from `agents.llm_model` — the live column would re-price every
    # closed month the day a client switched.
    #
    # **IT ADDS TO `overage_rate`, it does not replace it.** The plan's per-minute rate is
    # the base and the base-rate model (`rates.BASE_RATE_LLM_MODEL`) carries no surcharge
    # at all, which is what makes the column safe on a live database: every plan that
    # existed before it is NULL and bills exactly as it did.
    #
    # **NULL means "this plan quotes no model surcharge"** — an upgraded minute is billed
    # at `overage_rate` like any other. It is NOT "the surcharge is zero": giving the
    # better model away is a decision, never having been asked is not. The number is a
    # founder decision and no default is invented here, for `overage_rate_second`'s reason.
    llm_model_surcharge: Mapped[Decimal | None] = mapped_column(MONEY)
    # ADMIN-owned ceilings. The client cannot move these — that is what makes them a
    # ceiling rather than a suggestion.
    hard_cap_min: Mapped[int | None] = mapped_column(Integer)
    hard_cap_spend: Mapped[Decimal | None] = mapped_column(MONEY)
    # CLIENT-owned ceilings (D-34 R-11, SURFACES §2b:89). A client may set these as low
    # as they like — including 0, which is "stop my outbound calling now" — and may
    # never set one looser than the admin's. The EFFECTIVE cap is the stricter of the
    # pair, derived and never stored: `apps/api/billing/caps.py` holds that expression
    # once, and both the meter and the client route read it from there.
    client_cap_min: Mapped[int | None] = mapped_column(Integer)
    client_cap_spend: Mapped[Decimal | None] = mapped_column(MONEY)
    concurrency_ceiling: Mapped[int] = mapped_column(Integer, nullable=False, server_default="10")
    effective_from: Mapped[datetime | None]
    effective_to: Mapped[datetime | None]


class OneTimeCharge(PKMixin, Base):
    """Invoice charges that are not usage: `plans.setup_fee`, and (D-665) one row per rental
    period of a number held by an invoiced account (`billing/number_rental.py`). Each is
    billed ONCE under its own `ref`; the rental's ref names the number and the period.

    Append-only (hard rule 4), and it is a LEDGER rather than a flag column for the
    reason `credit_ledger` is: an invoice here is a DERIVED statement
    (`billing/invoice.py`), so anything it prints has to be re-derivable, and "has this
    tenant's setup fee been billed?" is a fact that must survive the invoice being
    regenerated, the plan being re-priced and the tenant being re-onboarded. A boolean
    on `plans` would move with the plan row; a row here is the tenant's own history.

    **`ux_one_time_charges_tenant_kind_ref` is what makes ONCE provable.** The writer
    (`billing/charges.py`) does an unconditional `INSERT … ON CONFLICT DO NOTHING` on
    `(tenant_id, kind, ref)`; there is no `WHERE NOT EXISTS` read-then-write anywhere on
    the path, so two invoice generations racing on the same tenant-month cannot both
    append (BACKEND-PATTERNS §5 — the guard is IN the write). The loser blocks on the
    index until the winner commits and then writes nothing.

    `ref` is in the key, not just `kind`, so hard rule 4 keeps its escape hatch: a setup
    fee that has to be undone is a NEW row (a negative amount under its own `ref`) which
    the same invoice prints as a credit line, never an edit or a delete of this one.

    `billing_month` is WHICH STATEMENT the charge belongs to, and it is not derivable
    from `occurred_at`: the fee belongs to the tenant's onboarding month, while
    `occurred_at` is the moment we recorded it — which is later, and possibly much later
    if that month's invoice is first rendered in arrears. Same separation, and the same
    reason, as `record_tier_correction` stamping the original call's month.

    `amount` is the fee AS BILLED, copied from the plan at the moment of billing rather
    than read back through the plan each time. `plans` rows are mutable, so a derived
    amount would let an edit today change a statement a client already paid.
    """

    __tablename__ = "one_time_charges"
    __table_args__ = (
        CheckConstraint("kind IN ('setup_fee', 'number_rental')", name="kind_enum"),
        # ONCE, enforced by the database rather than by a reader's `if`.
        Index("ux_one_time_charges_tenant_kind_ref", "tenant_id", "kind", "ref", unique=True),
        # The invoice's read: this tenant's charges for one billing month.
        Index("ix_one_time_charges_tenant_month", "tenant_id", "billing_month"),
    )

    # No `index=True`: the composite above leads with this column, so a single-column
    # index would be a strict prefix that no query can use (the argument migration
    # e7c3d10a9f52 records for `credit_ledger`), and this table is append-only too.
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String, nullable=False)
    # The dedupe key WITHIN a kind. `'onboarding'` for the setup fee: one onboarding per
    # tenant, so one setup charge per tenant.
    ref: Mapped[str] = mapped_column(Text, nullable=False)
    # What the invoice line says. Stored rather than derived from `kind` so a manually
    # appended compensating row can explain itself on the client's statement.
    description: Mapped[str] = mapped_column(Text, nullable=False)
    # Signed like `credit_ledger.delta`: a charge is positive, a reversal negative.
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    billing_month: Mapped[str] = mapped_column(Text, nullable=False)  # 'YYYY-MM' (IST)
    # Which plan row quoted the amount — provenance for a client who asks why.
    plan_id: Mapped[UUID | None] = mapped_column(ForeignKey("plans.id", ondelete="RESTRICT"))
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class SpendState(TimestampMixin, Base):
    """Per-tenant monthly counters; `capped` is the cap the compliance gate enforces.

    The ONE reader that can stop a call is `compliance.service.check_dispatch`, which
    every outbound path goes through — the campaign dispatch worker, the "call this
    lead" button and the instant-lead-callback webhook all call it. `apps/voice-runtime`
    reads NOTHING here (it acks a webhook and defers to ARQ — hard rule 3), so nobody
    should build on the idea that the runtime enforces spend. The remaining readers are
    reporting only: the client usage panel, the admin tenant detail and the attention
    queue.

    Inbound is deliberately outside all of it: the gate is outbound-only, because the
    caller initiated an inbound call and capping it would be an outage, not a control.

    `minutes_used`, `spend_used` and `capped` are all maintained by the post-call
    pipeline's upsert, in one statement: the flag is computed from the same accumulated
    totals that are being written, against the tenant's newest `plans` row, so two calls
    finishing at once cannot both read a pre-cap total and neither arm the cap. Either
    ceiling arms it (`hard_cap_min` or `hard_cap_spend`); a tenant with no plan row or a
    NULL ceiling is never capped.

    **Three writers, and the other two exist because the meter cannot clear the flag.**
    The meter is the writer that ARMS it, and a capped tenant meters nothing — so on the
    meter alone the flag can never clear itself. Both readers therefore check `month` as
    well: a cap belonging to a closed billing month is not a cap, without which an
    outbound-only tenant capped in July would be refused every dial in August with no
    call able to complete and clear it.

    The other two both go through `billing.caps.recompute_capped`, which recomputes
    `capped` from the counters ALREADY in the row — writing only the flag, only for the
    current month, never moving a total:

    - the CLIENT's `PUT /v1/billing/caps` (`caps.apply_client_caps`), so a client who
      lowers their own cap is stopped on the next dial rather than the dial after the
      next call happens to meter, and a client who raises it is released the same way;
    - OPS's `POST /v1/ops/tenants/{tenant_id}/spend-cap/recompute` (step-up confirmed
      per tenant, audited), which is what an operator runs after raising
      `plans.hard_cap_*` on the audited admin path. Raising a ceiling does not by itself
      release a derived flag, and the client's route is `realm="client"` — which a view-as
      session cannot reach, so an operator cannot press it for them —
      which used to leave a capped outbound-only tenant stopped until they acted or the
      IST month rolled over. `runbooks/calls-stopped.md` §2 walks the procedure.

    All three derive the flag from the one shared `over_cap_sql`, which is what stops
    three writers becoming three definitions. There is deliberately no writer anywhere
    that sets `capped` directly.
    """

    __tablename__ = "spend_state"

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), primary_key=True
    )
    month: Mapped[str] = mapped_column(Text, nullable=False)  # 'YYYY-MM' (IST billing month)
    minutes_used: Mapped[Decimal] = mapped_column(
        Numeric(14, 4), nullable=False, server_default="0"
    )
    spend_used: Mapped[Decimal] = mapped_column(MONEY, nullable=False, server_default="0")
    #: What the CLIENT owes for this month, at the CLIENT's rate — the other half of
    #: P1.3, and the number the compliance gate's ceiling, the client's own cap route and
    #: the client usage panel all compare against. `spend_used` above is what the ENGINE
    #: charged US; keeping both is what makes margin (`billed - paid`) answerable at all,
    #: including retrospectively.
    #:
    #: SAME TYPE AS `spend_used` EXACTLY (`MONEY` is NUMERIC(12,4)): the two are compared
    #: against caps by one expression and summed onto one screen, and a pair of money
    #: columns with different scales is how a rounding difference becomes a support
    #: ticket (hard rule 7).
    #:
    #: Declared here in the same sweep that closed P4.3's other seven — and it was the
    #: EIGHTH instance, created by migration `c4f18a6b90e2` in this same session and
    #: missed. That is the argument for the guard rather than the list: a rule kept by
    #: remembering is a rule that fails on the next migration, and this one failed on the
    #: one being written while the rule was being read.
    billed_inr: Mapped[Decimal] = mapped_column(MONEY, nullable=False, server_default="0")
    capped: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")


class CreditLedgerEntry(PKMixin, Base):
    """Prepaid credit balance, append-only (DATA-MODEL §8, D-39).

    Shipped in M1 even though the self-serve top-up UI is M2, and the reason is D-12:
    **metering is not retrofittable**. A balance derived after the fact from usage rows
    is a reconstruction, not a ledger — and the moment a client disputes a charge, the
    difference is the whole argument.

    `balance_after` is denormalized ON PURPOSE. The running balance could be summed
    from `delta`, but then every pre-dispatch check pays for a full-table aggregate, and
    a single bad row silently shifts every balance after it. Storing it makes each entry
    a self-contained assertion that can be verified against its predecessor.

    Append-only like the other ledgers (hard rule 4): a refund is a NEW entry, never an
    edit to the charge.

    **`(tenant_id, reason, ref)` is unique for entries at or after 2026-08-11 08:07 UTC**
    — migration f9c2b41a8e57, `ux_credit_ledger_tenant_reason_ref`, partial on
    `ref IS NOT NULL AND reason IN ('topup','usage','adjustment')`. Two facts about it
    are worth carrying next to the columns:

    - **`reason` is in the key, and `ref` alone is not unique.** Four earlier attempts
      proposed `UNIQUE (tenant_id, ref)` and all four were refused. `ref` is two
      namespaces in one column: a `usage` row carries a call id, a `topup` row carries
      whatever the bank printed, and `TopUpIn.payment_ref` accepts any 3-to-120-character
      string — a UUID among them. The platform TOLERATES that collision deliberately
      (`find_topup` and `charge_for_call` both scope their dedupe by reason), so a key
      without `reason` would turn a valid payment into a 500.
    - **It is partial on a cutoff**, because hard rule 4 forbids deleting the duplicates
      a pre-fix check-then-write race left behind. `scripts/reconcile_credit_ledger.py`
      repairs those balances with compensating entries and the duplicate rows REMAIN, so
      the residue is permanent and a full index could never build. The cutoff constant is
      `LEDGER_UNIQUE_INDEX_CUTOFF` in that script; the migration carries its own frozen
      copy and `tests/credit_ledger_unique_index_test.py` holds the two equal.

    The index is a backstop, not the primary guarantee: both dedupes are check-then-write
    under `lock_tenant_credits`, and `tests/credit_ledger_uniqueness_test.py` pins that
    the real writers cannot mint a duplicate key. What the index adds is protection from
    a FUTURE writer that forgets the lock — which is the failure mode an advisory lock
    can never cover, since it is only as good as every caller remembering it.

    `bonus` is covered by `ux_credit_ledger_bonus_ref` (migration c3a9f1e6b820) and
    `refund` by `ux_credit_ledger_refund_ref` on `(tenant_id, ref) WHERE reason =
    'refund'` (migration 817842cf3b97), keyed on the provider's refund id, so partial
    refunds of one payment separate exactly as two top-ups do.
    """

    __tablename__ = "credit_ledger"
    __table_args__ = (
        CheckConstraint(f"reason IN {CREDIT_REASONS!r}", name="reason_enum"),
        # The balance read (`_newest_balance`, and the credits panel behind it) is
        # `WHERE tenant_id = :tid ORDER BY occurred_at DESC, id DESC LIMIT 1`. This index
        # carries that ordering, so the plan walks to the newest row instead of sorting a
        # tenant's whole ledger to answer LIMIT 1. Declared with `text()` because the
        # DESC matters and is the point; autogenerate cannot diff expression indexes, so
        # migration a6f2e84b1d37 is the source of truth for its existence.
        Index(
            "ix_credit_ledger_tenant_recent",
            "tenant_id",
            text("occurred_at DESC"),
            text("id DESC"),
        ),
    )

    # NO `index=True`, deliberately: the composite above already leads with this column,
    # so a single-column index on it is a strict PREFIX and adds nothing a query can
    # use. Migration e7c3d10a9f52 dropped `ix_credit_ledger_tenant_id` for that reason
    # (step two of a6f2e84b1d37's two-step deprecation, hard rule 8), and `index=True`
    # left here would have autogenerate recreate it at the next revision. On an
    # append-only table a second index is a write cost with no read to pay it back.
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    # Signed: a top-up is positive, usage is negative. One column, one sign convention,
    # no "type flips the meaning" bug at 2am.
    delta: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    reason: Mapped[str] = mapped_column(String, nullable=False)
    # What caused it: a call id, a Razorpay payment id, an operator's note reference.
    ref: Mapped[str | None] = mapped_column(Text)
    balance_after: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    meta: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


LOT_SOURCES = ("topup", "grant", "bonus_legacy", "migration", "override")


class CreditLot(PKMixin, TimestampMixin, Base):
    """The credits ONE purchase created, with that purchase's two per-minute rates
    frozen onto them (D-547, PLAN §2.1, migration c9f3a71e58d2).

    WHY A SECOND TABLE BESIDE `credit_ledger` AND NOT TWO COLUMNS ON IT. A pack discount
    is delivered as a CHEAPER MINUTE, not as bonus credits, so "what does a minute cost
    this client?" stops having one answer per tenant and gains one answer per purchase.
    The ledger cannot hold that: it is append-only (hard rule 4) and a debit has to
    DECREMENT whatever it draws from, which is an UPDATE. So the money stays on the
    ledger — one signed balance, unchanged — and the TERMS live here, on a row that is
    allowed to shrink.

    WHAT IS FROZEN, AND WHAT MOVES. `clear_inr_per_min` / `studio_inr_per_min`,
    `source`, `pack_id`, `override_of_pack_id`, `tenant_id`, `ledger_entry_id` and
    `opened_at` are the TERMS of a sale that already happened; nothing may edit them and
    the `credit_lots_terms_frozen` trigger refuses an UPDATE that tries (invariant
    §2.3.3). `credits_remaining`, `closed_at` and `updated_at` move as the lot is spent.
    `credits_total` moves too, and only on one path: an operator RESTATING a
    mis-recorded payment (ADDENDUM 2 §2.2) — which is why the trigger's allowlist has
    four columns and not three, and why its name says TERMS rather than "immutable".
    A restatement changes HOW MUCH was sold, never WHAT IT WAS SOLD AT.

    NOT APPEND-ONLY, deliberately, so it is NOT in `APPEND_ONLY_TABLES`: the ledger is
    the audit trail (every debit appends a `usage` row carrying its `meta.lots` splits,
    invariant §2.3.5) and this table is the derived, mutable position those rows are
    re-derivable against — `SUM(credits_remaining) == balance` whenever the balance is
    non-negative (invariant §2.3.1).

    `ledger_entry_id` is UNIQUE: the credit-adding row that opened the lot names it
    exactly once, so a replayed payment cannot open a second lot for money that arrived
    once. That is the same guarantee `ux_credit_ledger_tenant_reason_ref` gives the
    ledger, expressed on this side of the link rather than trusted from the other.
    """

    __tablename__ = "credit_lots"
    __table_args__ = (
        CheckConstraint(f"source IN {LOT_SOURCES!r}", name="source_enum"),
        CheckConstraint("credits_total > 0", name="total_positive"),
        CheckConstraint(
            "credits_remaining >= 0 AND credits_remaining <= credits_total",
            name="remaining_within_total",
        ),
        CheckConstraint("clear_inr_per_min > 0", name="clear_rate_positive"),
        # Invariant §2.3.6 at the row level: the premium rung is never the cheap one.
        # A card that inverted them would sell a Studio minute below a Clear minute and
        # every margin figure downstream would be struck against the wrong leg. Named for
        # the RUNGS since 19 Sep 2026 — it was `cartesia_not_below_sarvam`, which named two
        # vendors, one of which no longer speaks on this product at all.
        CheckConstraint("studio_inr_per_min >= clear_inr_per_min", name="studio_not_below_clear"),
        # THE FIFO SCAN, and the only index this table needs. `billing/lots.py::consume`
        # reads `WHERE tenant_id = :t AND closed_at IS NULL ORDER BY opened_at, id`;
        # partial on the predicate because a spent lot is the steady state and is never
        # scanned again. Declared in migration c9f3a71e58d2 — autogenerate cannot diff a
        # partial index, so the migration is its source of truth.
        Index(
            "ix_credit_lots_fifo",
            "tenant_id",
            "opened_at",
            "id",
            postgresql_where=text("closed_at IS NULL"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    #: Where the credits came from — `LOT_SOURCES`. It is not derivable from the ledger
    #: reason: `grant` and `bonus_legacy` are both `bonus`-shaped money on the ledger and
    #: are sold at different rates (PLAN §0 Q4), and `migration` and `override` have no
    #: ledger reason of their own at all.
    source: Mapped[str] = mapped_column(Text, nullable=False)
    #: The catalogue row the rates were copied from, for a lot that came from a pack.
    #: NULL for a grant, a migration, or a free-amount top-up priced by the Q3 rule.
    pack_id: Mapped[str | None] = mapped_column(Text)
    #: For an operator RATE OVERRIDE (PLAN §0 Q6, "sell this lot at pack X's rates"): the
    #: pack whose rates were borrowed. Named on the lot rather than in an audit note only,
    #: because the rate a client is spending at must be explainable from the lot itself.
    override_of_pack_id: Mapped[str | None] = mapped_column(Text)
    credits_total: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    credits_remaining: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    clear_inr_per_min: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    studio_inr_per_min: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    ledger_entry_id: Mapped[UUID] = mapped_column(
        ForeignKey("credit_ledger.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    #: FIFO's sort key, and its own column rather than `created_at` because the two answer
    #: different questions: `opened_at` is when the client bought these credits (a
    #: migration lot back-dates nothing, but an operator correction may), `created_at` is
    #: when this row was written.
    opened_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    #: Set the moment `credits_remaining` reaches zero, and cleared again if an upward
    #: restatement puts credits back on it. NULL is the whole of "open" — the FIFO index
    #: is partial on it, so a lot's state is a fact the query planner can use.
    closed_at: Mapped[datetime | None] = mapped_column()
    #: When the credit still on this lot lapses (D-840): set at opening on a pack purchase
    #: while `Settings.credit_pack_expiry_months` is set, NULL otherwise and on every lot
    #: opened before it was. Frozen like the other terms.
    expires_at: Mapped[datetime | None] = mapped_column()


class PlatformAiSpend(Base):
    """WHAT THE DASHBOARD-AI KEY HAS COST **US** THIS MONTH, across every tenant.

    G-3 says WHYB Voice owns the dashboard-AI credential and absorbs the cost — Azure
    OpenAI in `AZURE_LOCATION` since D-410, and this sentence said "the Gemini
    credential" for long enough that the pricing block at the top of this same file had
    already been re-argued for `gpt-4o-mini` while this one had not. The VENDOR is named
    where the vendor is decided (`workers/extraction.py::azure_credentials`) rather than
    restated on an ORM row, because that is the half that moves. That makes an
    unbounded bug a bill addressed to us, and no per-tenant quota can see it: a hundred
    tenants each politely inside their own ceiling is still a hundred ceilings of our
    money. This row is the brake that is independent of all of them
    (`billing/ai_quota.py::platform_brake_tripped`).

    WHY A TABLE AND NOT A SUM OVER `usage_events`. The obvious implementation — sum the
    AI rows across all tenants — is **unaskable in app code**. `usage_events` is FORCE
    RLS'd, an untenanted session sees zero rows by design (`db/session.py`), and hard
    rule 1 forbids reaching for the admin DB role to get around that. So the platform's
    own total has to be maintained where a tenant transaction can write it and any
    session can read it: no `tenant_id`, no policy, exactly the shape `platform_state`
    and `platform_settings` already have and for the same reason.

    WHY NOT A COLUMN ON `platform_state`. That row is the load-shed mode and the big red
    switch — read on every dispatch tick by every tenant. Incrementing it on every
    console button press would serialize an unrelated hot path behind an AI counter.
    Keyed by MONTH here, so the contended row is one per month and rolls over on its own
    instead of needing a reset job.

    NOT append-only, and it must not be: it is a counter, not a ledger. The LEDGER is
    `usage_events` — every rupee counted here is re-derivable from the per-tenant rows
    that produced it, which is what makes a counter safe to keep. `requests` is carried
    beside the money because a brake that has tripped needs an operator to be able to
    tell a price spike from a request storm without opening a psql.
    """

    __tablename__ = "platform_ai_spend"

    # IST billing month, 'YYYY-MM' — the same month `billing/service._IST_MONTH` cuts
    # the per-tenant rows on, so the platform total and the tenant totals close on the
    # same instant.
    month: Mapped[str] = mapped_column(Text, primary_key=True)
    spend_inr: Mapped[Decimal] = mapped_column(MONEY, nullable=False, server_default="0")
    requests: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class PlatformTtsVolume(Base):
    """**HOW MANY STUDIO MINUTES THE WHOLE PLATFORM SPOKE THIS MONTH**, and the characters
    behind them — the volume every Cartesia cost figure on the ops console is struck at.

    WHY IT EXISTS AT ALL (D-556, 9 Sep 2026). Cartesia is not billed per minute: it is a
    monthly subscription with an included credit allotment and an overage past it
    (`billing/rates.CartesiaPlan`). A subscription has no per-minute price until a VOLUME is
    named, so "what does a Studio minute cost us" is a question about this row. The ops
    console used to answer it with the plan's cheapest possible minute — ₹4.3639, reachable
    only at ~2,315 call-minutes a month — printed under a column headed "COSTS US" with no
    volume anywhere near it. The founder read it and said the leg could not cost that
    little. He was right.

    WHY A COUNTER AND NOT A SUM OVER `usage_events` — `PlatformAiSpend`'s argument above,
    verbatim and for the identical reason. The allotment is bought once for the whole
    deployment, so the figure is a CROSS-TENANT sum; `usage_events` FORCEs RLS,
    `admin_session` widens the policy on `organizations` alone, and hard rule 1 forbids
    reaching for the admin DB role. ⚠ **AND THE FIRST BUILD OF THIS FEATURE DID IT THE
    OTHER WAY**: it walked the client book, one session and two aggregates per account, the
    shape `billing/spend_routes.fleet_spend` uses. That is correct and it does not scale on
    a READ a console refreshes — measured on this repository's own development database,
    8,480 organizations, it turned one rate-card read into 8,480 session checkouts. A board
    an operator opens deliberately can afford that shape; a screen that polls cannot.

    **TWO INDEPENDENT COUNTS, AND THAT IS THE WHOLE VALUE OF THE ROW.** `characters` is what
    the BYOK synthesizer actually spoke; `call_minutes` is what those same calls actually
    billed. Cartesia sells CREDITS, which are characters, so the plan is priced off the
    first and divided by the second — and `rates.TTS_ASSUMED_CHARS_PER_CALL_MINUTE`
    (360-540, unmeasured, pilot gate 12) never enters the number an operator reads as
    today's cost. Deriving either from the other would put the assumption back inside the
    measurement built to replace it.

    NOT append-only, and it must not be: it is a counter, not a ledger. The LEDGER is
    `usage_events`, every figure here is re-derivable from the rows that produced it, and
    migration `f7c2a94e18b3` backfills exactly that way — which is also why its downgrade
    can simply drop the table.
    """

    __tablename__ = "platform_tts_volume"

    # IST billing month, 'YYYY-MM' — `billing/plans.ist_billing_month`'s own cut, so this
    # total and the per-tenant totals close on one instant.
    month: Mapped[str] = mapped_column(Text, primary_key=True)
    # The VENDOR's own name. A second plan-billed vendor is a row here, never a column —
    # though `ops/model_pricing.PLAN_BILLED_TTS_PROVIDERS` is pinned at one member until a
    # `usage_events` row can say which vendor spoke it.
    provider: Mapped[str] = mapped_column(Text, primary_key=True)
    # NUMERIC and not an integer: `usage_events.qty` on a `tts_kchars` row is NUMERIC(14,4)
    # and carries a fraction, so rounding on the way in would lose characters we paid for.
    characters: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False, server_default="0")
    call_minutes: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, server_default="0"
    )
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class PlatformSpeakingRate(Base):
    """**HOW MANY CHARACTERS THE FLEET'S AGENTS SPEAK PER MINUTE OF CALL** — the number the
    whole TTS cost model divides by, and until D-557 the one number in it that was a guess.

    WHY IT EXISTS. `rates.TTS_ASSUMED_CHARS_PER_CALL_MINUTE` is TRD §10.1's 360-540 band,
    which the doc itself calls unmeasured (pilot gate 12); it is the single biggest lever in
    the cost model, worth ₹1.12 a minute on the Studio floor and ₹0.42 on the Clear one.
    `billing/tts_speaking_rate.py` measured it from our own transcripts — and nothing
    consumed the measurement: every floor and margin still divided by 540. This counter is
    what a page can read in one row so the arithmetic can use the reading.

    WHY A COUNTER AND NOT THE WALK. `PlatformTtsVolume`'s argument above, for the identical
    reason: `calls` and `transcript_turns` FORCE RLS, an untenanted read of either returns
    zero rows and reports SUCCESS, and the per-tenant walk that answers it honestly costs
    one session checkout per account — 8,480 of them on this repository's own development
    database. The walk survives on the board an operator opens, because percentiles need one
    sample per call and no counter can hold a distribution. The COST MODEL needs only the
    pooled rate, and a pooled rate is three running totals.

    **THREE INDEPENDENT TOTALS.** `agent_chars` is what the agent said, `call_seconds` is how
    long those calls lasted, `calls` is how many there were — the third is not decoration:
    it is what `TTS_SPEAKING_RATE_MIN_CALLS` is judged against, and a pooled figure with no
    sample size behind it is exactly the "small number laundered into a fact" hard rule 11
    exists to stop.

    **EVERY VOICE, WHICH IS WHY IT IS NOT A COLUMN ON `PlatformTtsVolume`.** That table is a
    BILLING volume — Cartesia characters on calls whose leg could be priced — because it
    prices a subscription. How fast an agent talks is a fact about the agent, the same fact
    whichever vendor synthesizes it, and it is applied to the Clear floor. Different
    population, different key, different question.

    NOT append-only, and it must not be: it is a counter. The LEDGER is `usage_events`; the
    SOURCE here is `transcript_turns`, and migration `a3f81c2e6d94` backfills straight from
    it, which is also why its downgrade can simply drop the table.
    """

    __tablename__ = "platform_speaking_rate"

    # IST billing month, 'YYYY-MM' — `billing/plans.ist_billing_month`'s cut, the same one
    # the meter attributes the call by.
    month: Mapped[str] = mapped_column(Text, primary_key=True)
    calls: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    # A character count is an integer and nothing divides before summing.
    agent_chars: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default="0")
    # Seconds, the unit every duration in this codebase lives in. NUMERIC because the
    # meter's own duration is a Decimal.
    call_seconds: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, server_default="0"
    )
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class PlatformAiUsage(PKMixin, Base):
    """One metered unit of AI spend the PLATFORM paid for, with no tenant behind it (D-499).

    THE SECOND AI LEDGER, and it exists because the first one has a tenant in its primary
    key. `usage_events` is FORCE RLS'd and tenant-scoped; an operator asking the admin
    copilot a question has no tenant at all, so their spend has exactly three possible
    homes and two of them are wrong — a client's ledger (which is charging somebody for our
    own support work), nowhere (hard rule 7, in as many words), or here.

    SAME UNITS, SAME SCALE, SAME `ref` DISCIPLINE as the tenant ledger, deliberately:
    `AI_ASSIST_UNIT_TYPES` on both, `MONEY` on both, and a server-minted `assist:<uuid>`
    key on both — enforced HERE by `ck_platform_ai_usage_ref_shape` in the database as
    well as by `ai_quota._ASSIST_REF_RE` in Python, because `ref` is the meter's off
    switch and a caller-chosen key is a way to spend our credential for free.

    `admin_user_id` is the attribution `usage_events` has no equivalent for. A tenant's
    assist is the tenant's, whichever member clicked; here the payer is the platform, so
    the operator is the only answer to "who spent this" worth recording.

    `viewing_tenant_id` IS NOT A PAYER and nothing prices it. It records the account an
    operator had open — a tenant admin page, or a D-22 view-as session — so "what did we
    spend supporting this client" is a query rather than an archaeology. SET NULL on
    delete: platform accounting outlives the account it was about.

    Append-only (migration `f2c81a4d05e7`, `db/registry.APPEND_ONLY_TABLES`). Unlike
    `PlatformAiSpend` above — which is a COUNTER and re-derivable — this is the ledger the
    counter is derived from, so hard rule 4 binds it exactly as it binds `usage_events`.
    """

    __tablename__ = "platform_ai_usage"

    #: WHO SPENT IT, when a person did. NULLABLE since migration `c6b1f0d47e83`, paired
    #: with `system_actor` under `ck_platform_ai_usage_one_actor` so EXACTLY ONE of the two
    #: is always present. The property this column was defending is unchanged and is stated
    #: on its own migration comment — "a row of our own spend nobody can be asked about is
    #: the one shape this ledger must not be able to hold". That is about ACCOUNTABILITY,
    #: not about a human: a named cron is answerable in exactly the way an anonymous NULL is
    #: not, and a background sweep that spends our key had no honest home here before.
    admin_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("admin_users.id"))
    #: The JOB that spent it, when no operator did — `caller_embed`, and whatever joins it.
    #: A NAME and never a fabricated user id: inventing an operator on an APPEND-ONLY ledger
    #: is a lie that can never afterwards be corrected (hard rule 4), which is why D-502
    #: reported this gap rather than papering over it and why this closes it with a column
    #: instead of a placeholder uuid.
    system_actor: Mapped[str | None] = mapped_column(Text)
    viewing_tenant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL")
    )
    unit_type: Mapped[str] = mapped_column(Text, nullable=False)
    qty: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    unit_cost_paid: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    ref: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    #: Ids, a model name and a feature name. Never a prompt and never an answer (rule 6).
    meta: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    __table_args__ = (
        CheckConstraint("qty >= 0", name="qty_not_negative"),
        CheckConstraint("unit_cost_paid >= 0", name="cost_not_negative"),
        CheckConstraint(
            "ref ~ '^assist:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'",
            name="ref_shape",
        ),
        # EXACTLY ONE ACTOR — an operator or a named job, never both and never neither.
        CheckConstraint(
            "(admin_user_id IS NOT NULL) <> (system_actor IS NOT NULL)", name="one_actor"
        ),
        Index("ux_platform_ai_usage_unit_ref", "unit_type", "ref", unique=True),
        Index(
            "ix_platform_ai_usage_occurred",
            text("occurred_at DESC"),
            "admin_user_id",
        ),
    )


class PlatformListRate(Base):
    """One published list rate, and the instant it came into force (D-492).

    THE SELF-SERVE MINUTE PRICE ACQUIRES A VALID TIME. `Settings.self_serve_inr_per_min` is
    one number with no history — `platform_settings` is keyed by `key`, so an operator's
    change OVERWRITES the row — and two money readers were asking it a question it cannot
    answer: `billing/service.calling_revenue_inr` re-priced a CLOSED month's minutes at
    today's setting, and `workers/pipeline` debited a LATE-SETTLING call at next month's.
    A row here says what the rate was, from when.

    APPEND-ONLY (hard rule 4) and effective-dated, which here is one property: a correction
    is a NEW row at a distinct `effective_from`, never an edit, so a statement re-rendered a
    year later resolves the figure it was struck at. The trigger is the blanket
    `whyb_forbid_mutation` with no carve-out — unlike `platform_secrets`, nothing in this
    table ever needs an in-place edit.

    NOT tenant-scoped and never will be: one published price for the whole self-serve motion
    at an instant, and a MANAGED client's price is their `plans` row rather than this. It is
    `platform_*`-named for the family it belongs to and registered in
    `db/registry.RLS_EXEMPT_TENANT_COLUMNS` with that as the written reason (the RLS sweep's
    rule 7a REQUIRES a `platform_*` table to appear there).

    Declared as an ORM model so `Base.metadata` knows about it and `check_rls_coverage` can
    compare the live schema against it; `billing/list_rates.py` is the reader and the writer,
    and it uses SQL text like every other money reader in this package.
    """

    __tablename__ = "platform_list_rates"

    #: WHICH published rate this row dates — the name of the `Settings` field it mirrors, so
    #: nothing has to guess the relation. Text and not an enum for `platform_model_prices
    #: .model`'s reason: a figure read back for a historical statement must resolve even for
    #: a key this build no longer carries. Today there is exactly one,
    #: `billing/list_rates.SELF_SERVE_PER_MIN`.
    rate_key: Mapped[str] = mapped_column(Text, primary_key=True)
    #: The instant this figure becomes the published rate. Part of the PK with `rate_key`, so
    #: two writes at one instant collide rather than silently both existing. Resolution at
    #: instant T is this key's row with the greatest `effective_from <= T`
    #: (`ix_platform_list_rates_key`).
    effective_from: Mapped[datetime] = mapped_column(primary_key=True)
    #: INR, at `MONEY`'s scale — `usage_events.unit_cost_paid`'s storage precision, which is
    #: also what `billing/rates.prepaid_billed_inr` quantizes a wallet debit at, so the rate
    #: and the debit derived from it round in one place. NUMERIC, never a float.
    inr_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    #: The operator whose console write published it. NOT NULL, referencing `admin_users`
    #: exactly as `platform_settings.updated_by` does: every row here was typed by a person.
    recorded_by: Mapped[UUID] = mapped_column(ForeignKey("admin_users.id"), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    #: WHY the price moved, in the operator's words — the `reason` the ops console already
    #: requires for the setting change this row dates.
    source_note: Mapped[str] = mapped_column(Text, nullable=False)


class PlatformListRateCancellation(Base):
    """A rate card WITHDRAWN before it took effect, recorded rather than deleted (D-550).

    A card is twelve `platform_list_rates` rows sharing one `effective_from`, so that
    instant names it exactly — which is why it is this table's whole primary key: a
    repeated Cancel is a no-op rather than a second row, and two operators withdrawing the
    same card collide instead of both succeeding.

    **WHY A COMPENSATING ROW AND NOT A RE-RECORD OF THE OLD CARD.** The obvious withdrawal
    is "put the previous card back", and it cannot be done safely: `platform_list_rates`'
    PK forbids two rows sharing an instant, so the restoring card must land at least one
    microsecond after the withdrawn one — and for that microsecond `card_at` answers a card
    NOBODY APPROVED. A purchase landing inside it freezes those rates onto its lot for the
    life of that credit. The window is too small to hit on purpose and too real to write
    down as safe on a money path, so the withdrawal is its own fact and `card_at` skips a
    cancelled instant instead.

    **APPEND-ONLY (hard rule 4), and here that is not bookkeeping.** A withdrawal that
    could itself be un-recorded would spring the cancelled card back into force on every
    reader at once, with no DDL and no diff to show for it. Blanket
    `whyb_forbid_mutation` plus `whyb_forbid_truncate`, both `ENABLE ALWAYS` so
    `session_replication_role = replica` cannot switch immutability off.

    **HOLDS NO DATA PRINCIPAL'S DATA.** Three columns and an operator: which card, when it
    was withdrawn, by which `admin_users` row, and the operator's stated reason. A client
    is not identified here even indirectly — a card is platform-wide — so it is registered
    in `ERASURE_EXEMPT` on that ground rather than erased. NOT tenant-scoped and never will
    be, which is also why it appears in `db/registry.RLS_EXEMPT_TENANT_COLUMNS`.

    Declared as an ORM model for `PlatformListRate`'s reason and for one more: the restore
    drill seeds and probes every table in `APPEND_ONLY_TABLES` through `Base.metadata`, so
    a ledger with no model here is a ledger whose immutability the drill silently never
    tests. `billing/list_rates.py` is the reader and the writer, in SQL text like every
    other money reader in this package.
    """

    __tablename__ = "platform_list_rate_cancellations"

    #: WHICH card was withdrawn: the `effective_from` its twelve `platform_list_rates` rows
    #: share. The whole PK, deliberately — see the class docstring.
    effective_from: Mapped[datetime] = mapped_column(primary_key=True)
    cancelled_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    #: The operator who withdrew it. NOT NULL against `admin_users`, as every row in this
    #: family is: a pricing act is always somebody's.
    cancelled_by: Mapped[UUID] = mapped_column(ForeignKey("admin_users.id"), nullable=False)
    #: WHY, in the operator's words — `platform_list_rates.source_note`'s reason: a pricing
    #: act with no stated ground cannot be audited afterwards.
    reason: Mapped[str] = mapped_column(Text, nullable=False)


class RefundIntent(PKMixin, Base):
    """A refund this platform has COMMITTED TO ASKING THE PROVIDER FOR, written before
    the ask (D-511).

    **WHY A CLAIM TABLE AND NOT A READ OF `credit_ledger`.** The refund ceiling — "the
    refunds of one payment may not add up to more than the payment" — used to be checked
    against the `refund` rows already on the wallet. That check is correct and it was in
    the wrong place: `issue_tenant_refund` read it inside one `tenant_session`, and
    `pg_advisory_xact_lock` is released by that transaction's COMMIT, so the lock was gone
    before the provider was called. Two operators refunding ₹2,000 and ₹1,000 against a
    ₹2,500 top-up at the same moment both read "nothing refunded yet", both passed the
    ceiling, and both issued a provider refund — ₹500 returned that the client never paid,
    as two compensating entries an append-only ledger cannot take back (hard rule 4). The
    sequential case was closed; the concurrent one was not, and the comment on the route
    said otherwise.

    A ledger row cannot close it, because the money movement it records does not exist
    yet: the provider has not been called, and the refund id the entry is keyed on is the
    provider's answer. So the claim is its own fact, taken and COMMITTED before the
    network call, and the ceiling is checked against claims rather than against
    settlements. Nothing else reads this table; `credit_ledger` remains the record of
    money.

    **NOT append-only, deliberately, and it must never join
    `db/registry.APPEND_ONLY_TABLES`.** It is a claim, in the sense
    `outbox_messages`/`webhook_inbox_events` are (BACKEND-PATTERNS §4): a claim whose
    provider call then FAILED has to be released, or a transient 502 would permanently
    shrink what a client can be refunded. `payments.release_refund_claim` is that DELETE
    and it is the only one.

    `refund_key` is `payments.refund_idempotency_key(payment_id, amount)` — the very key
    sent to the provider — so the unique index and the provider's own idempotency collapse
    the SAME set of requests: a second click on one refund is one row here and one refund
    there. That is what lets the route keep treating a repeat of an amount already claimed
    as a replay rather than as a breach of the ceiling.
    """

    __tablename__ = "refund_intents"
    __table_args__ = (
        # A refund of nothing, or of a negative amount, is not a refund. The route
        # refuses both; this is the database saying so where a future writer cannot
        # forget it.
        CheckConstraint("amount_inr > 0", name="amount_positive"),
        # THE claim. One row per (tenant, provider idempotency key) — so a re-click, a
        # retried request and two concurrent identical asks are one claim, and the loser
        # of the race blocks on the index rather than adding to the total.
        Index("ux_refund_intents_tenant_key", "tenant_id", "refund_key", unique=True),
        # The ceiling's own read: everything claimed against one payment.
        Index("ix_refund_intents_tenant_payment", "tenant_id", "payment_ref", unique=False),
    )

    # No `index=True`: both composites above lead with this column (the argument
    # `one_time_charges` records).
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    #: The provider payment this refund is against — the same value `credit_ledger`
    #: carries as a `topup` row's `ref`.
    payment_ref: Mapped[str] = mapped_column(Text, nullable=False)
    #: `payments.refund_idempotency_key(payment_id, amount, attempt)`. Stored rather than
    #: derived on read so the unique index is over the exact string the provider was given.
    refund_key: Mapped[str] = mapped_column(Text, nullable=False)
    #: INR, NUMERIC never float (hard rule 7), at the ledger's own storage scale so a
    #: claim and the compensating entry it becomes are the same number.
    amount_inr: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    #: When this attempt failed definitively (the provider refused it, it never connected,
    #: or `refund.failed` arrived). A failed claim no longer counts against the refund
    #: ceiling, and it is kept so the next attempt of the same amount derives a NEW key:
    #: the provider may answer a reused key with the failed refund.
    failed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    #: The provider refund id this claim became, once the provider answered. What
    #: `refund.failed` matches on, so a late event for an older attempt fails only that one.
    refund_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: WHEN the claim was taken, which is `created_at` and nothing else. There is
    #: deliberately no second `claimed_at` beside it: a claim exists from the instant it
    #: is written, so the two would be one moment stored twice — a column nothing reads,
    #: which `scripts/check_half_wired.py` refuses, correctly, and which it caught here.
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


#: The three states a self-serve top-up attempt can be in, and the CHECK the database
#: renders from them (`ck_topup_attempts_status_enum`, migration e9b24c73f105).
#:
#: There is deliberately no `pending` and no `cancelled`. "Pending" is `created` plus the
#: passage of time, and a clock stored in a status column is a row that goes wrong
#: whenever nothing has run recently — the screen decides how old is old. "Cancelled"
#: would be the browser's word for closing a window, and the browser is not a source of
#: truth about a payment (`billing/payment_routes.py`).
#:
#: `authorized` (D-699, migration e1a7c93b5d24): the bank approved the payment and
#: Razorpay has not captured it yet. Auto-capture normally follows within moments, and a
#: payment never captured within the capture window is refunded by Razorpay itself
#: (`payments/payments/capture-settings.md`, read 9 Oct 2026). The client sees "verifying".
TOPUP_ATTEMPT_STATUSES: tuple[str, ...] = ("created", "authorized", "captured", "failed")


class TopUpAttempt(PKMixin, TimestampMixin, Base):
    """A self-serve top-up that was STARTED — whatever became of it.

    **WHY THIS IS NOT `credit_ledger` AND MUST NEVER BECOME IT.** The wallet is the
    ledger; nothing on this row is money and nothing here is ever summed into a balance.
    What this records is the state of an ATTEMPT at the provider, which is exactly the
    thing a ledger of completed movements cannot hold: a declined card moves no money, so
    it has no entry, so a client came back to a screen that looked as though they had
    never tried. That silence is what this closes.

    So it is UPDATEd in place and is deliberately absent from
    `db/registry.APPEND_ONLY_TABLES`. Hard rule 4 protects the assertions that add up to a
    balance; an attempt's status is not one of them, and the asymmetry is the whole reason
    for a separate table — a lost UPDATE here costs a stale word on a screen and can never
    cost or double a rupee. The append-only record of a captured payment already exists,
    one table over, keyed on the provider's payment id.

    **`idempotency_records` was considered first and cannot do this.** Its `scope_key` is
    an HMAC fingerprint with no `tenant_id`, so it carries no RLS policy and cannot be read
    back per tenant, and it expires in about 24 hours — shorter than some payments take to
    settle, and far shorter than a client's memory of having paid.

    **ONCE-NESS IS THE RECEIPT.** `payments.topup_receipt` derives it server-side from
    (tenant, amount, a 15-minute window), which is the same key the intent route claims its
    idempotency under — so the double click that produces one order also produces one row
    here, held by `ux_topup_attempts_tenant_receipt` rather than by both writers
    remembering to look first.
    """

    __tablename__ = "topup_attempts"
    __table_args__ = (
        CheckConstraint("amount_inr > 0", name="amount_positive"),
        CheckConstraint(f"status IN {TOPUP_ATTEMPT_STATUSES!r}", name="status_enum"),
        Index("ux_topup_attempts_tenant_receipt", "tenant_id", "receipt", unique=True),
        # The webhook's read: a captured or failed event names an order id. NOT unique —
        # a deployment that cannot create orders writes NULL here, and many NULLs are not
        # a conflict in Postgres, but the uniqueness that matters is on the receipt above
        # rather than on a subtlety a reader would have to know.
        Index("ix_topup_attempts_tenant_order", "tenant_id", "provider_order_id"),
        # The screen's read — newest first for one tenant. `text()` because the DESC is
        # the point and autogenerate cannot diff expression indexes; migration
        # e9b24c73f105 is the source of truth for its existence, exactly as
        # `ix_credit_ledger_tenant_recent` records above.
        Index(
            "ix_topup_attempts_tenant_recent",
            "tenant_id",
            text("created_at DESC"),
            text("id DESC"),
        ),
    )

    # No `index=True`: all three composites above lead with this column, so a
    # single-column index on it is a strict prefix that no query can use.
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    #: OUR reference (`payments.topup_receipt`). The client sees this one, and it is what a
    #: bank transfer quotes on a deployment that cannot take a card.
    receipt: Mapped[str] = mapped_column(Text, nullable=False)
    #: The provider's order id, NULL when this deployment holds no API secret and nothing
    #: was created (`payment_capability().creates_orders`).
    provider_order_id: Mapped[str | None] = mapped_column(Text)
    #: The provider's payment id once one exists — the same string the `credit_ledger`
    #: top-up carries as its `ref`, which is what lets one screen show an attempt beside
    #: the credit it became without either table knowing about the other.
    provider_payment_id: Mapped[str | None] = mapped_column(Text)
    #: INR, NUMERIC never float (hard rule 7), at the ledger's own storage scale.
    amount_inr: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    #: The catalogue pack this attempt priced, or NULL for a free-form amount.
    pack_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="created")


#: The four states a trial can be in (D-536). `active` is the only one that changes what
#: the platform DOES; the other three are all "over" and differ only in WHY, which is the
#: fact an operator and the erasure sweep both need — a client who CONVERTED keeps their
#: data, and the two who did not do not.
TRIAL_STATUSES = ("active", "converted", "expired", "stopped")
#: `TenantTrial.origin`: the account's birth trial, or a gift an operator gave.
TRIAL_ORIGINS = ("signup", "operator")

#: The terminal states that mean the client did NOT buy. Named rather than spelled as
#: "everything except converted", because the sweep that erases a non-converting client's
#: personal data reads it and a fifth status must be argued INTO an irreversible act
#: rather than fall into it by default.
TRIAL_NON_CONVERTING_STATUSES = ("expired", "stopped")


class TenantTrial(PKMixin, TimestampMixin, Base):
    """A time-boxed period during which this client is BILLED NOTHING (D-536).

    **IT IS NOT `plan_tier = 'trial'`, AND CONFLATING THE TWO IS THE MESS THIS DOCSTRING
    EXISTS TO PREVENT.** `plan_tier` answers two standing questions about a MOTION — does
    this account pay from a wallet (`billing/rates.PREPAID_TIERS`, which contains `trial`)
    and did a stranger open it unattended (`compliance/service.SELF_SERVE_TIERS`, which
    also contains `trial`) — and it has no clock. This row answers a third, temporary one:
    *is this account, right now, inside a period we agreed to fund?* A `managed` client on
    a retainer can be given a trial and a `trial`-tier signup can be outside one, so a
    column that already means two things could not be made to mean a third without
    breaking both. Nothing here reads or writes `plan_tier`; nothing there reads this.

    **APPEND-ONLY? NO, AND DELIBERATELY.** This is a STATE row, not a ledger: it is
    UPDATEd once, from `active` to a terminal status, and it is never summed into a
    balance. The money facts a trial produces stay where money facts live — `usage_events`
    records every minute and its `unit_cost_paid` exactly as it always did (that is how
    anyone can say what a trial cost us), and `credit_ledger` records nothing, because
    nothing moved. A lost UPDATE here costs a word on a screen and one extra sweep tick;
    it cannot cost a rupee. `topup_attempts` is the same argument in the same module.

    **ONE ACTIVE TRIAL PER TENANT**, enforced by `ux_tenant_trials_active` (partial unique
    on `tenant_id WHERE status = 'active'`, migration a71f3c9e5d84) rather than by a
    reader's `if` — two operators starting a trial at once would otherwise both read "none
    open" and both insert, and the account would then have two end dates.
    """

    __tablename__ = "tenant_trials"
    __table_args__ = (
        CheckConstraint(f"status IN {TRIAL_STATUSES!r}", name="status_enum"),
        # A trial of zero days is a trial nobody got; 365 is a year, past which "trial"
        # is not the word for the arrangement and a plan row is. The ceiling is here as
        # well as at the API boundary because this is the one that cannot be bypassed by
        # a script, and because there is NO SPEND CEILING (the founder's explicit choice,
        # D-536): days are the only bound this arrangement has, so they are bounded twice.
        CheckConstraint("days >= 1 AND days <= 365", name="days_range"),
        CheckConstraint("ends_at > started_at", name="ends_after_start"),
        # The free minutes a trial carries (D-697): test-call minutes, bounded like the days.
        # NULL only on a trial opened before D-697, which has no minutes cap.
        CheckConstraint(
            "free_minutes IS NULL OR (free_minutes >= 1 AND free_minutes <= 1000)",
            name="free_minutes_range",
        ),
        # `active` and "not yet ended" are ONE fact, so they are stored once and asserted
        # equal. Without this a row can read `expired` with no `ended_at` — which the
        # erasure sweep would then schedule from a NULL and skip for ever.
        CheckConstraint("(status = 'active') = (ended_at IS NULL)", name="ended_iff_not_active"),
        CheckConstraint(f"origin IN {TRIAL_ORIGINS!r}", name="origin_enum"),
        # At most one open trial per client. Partial, like `uq_tenant_erasure_requests_open`
        # and for the identical reason: the CLOSED rows are history and there may be many.
        Index(
            "ux_tenant_trials_active",
            "tenant_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        # The read every surface makes: this tenant's newest trial. Carries the ordering
        # so the plan walks to the newest row instead of sorting the account's history,
        # the same shape `ix_credit_ledger_tenant_recent` takes.
        Index(
            "ix_tenant_trials_tenant_recent",
            "tenant_id",
            text("started_at DESC"),
            text("id DESC"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    #: What the operator TYPED. `ends_at` is derived from it at start, but the typed
    #: number is kept because it is what the founder agreed with the client and what an
    #: operator will look for when a client says "you gave us thirty days".
    days: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    #: When it runs out if nobody touches it. The sweep ends it; a trial past this instant
    #: has ALREADY stopped bypassing the credit gate (`trials.trial_billing_active` asks
    #: the clock as well as the status), so a late sweep costs an operator a stale word
    #: and never a free minute.
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="active")
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Why it ended, in the operator's own words when a human ended it, and a fixed
    #: sentence when the clock did. Required at the API boundary for the reason
    #: `admin/routes.LifecycleIn.reason` is: an unexplained end to a funded period is the
    #: ticket nobody can close.
    ended_reason: Mapped[str | None] = mapped_column(Text)
    #: THE EARLIEST INSTANT A NON-CONVERTING CLIENT'S PERSONAL DATA MAY BE ERASED — the
    #: grace period the founder sets, stamped when the trial ends so it is a FACT about
    #: this trial rather than a setting that could move under a client who is already in
    #: the window. STAMPED PROVISIONALLY AT START as `ends_at + grace` — not NULL, as this
    #: comment used to say — and that provisional value is what carries the agreed grace:
    #: `end_trial` re-derives the period from `erase_after - ends_at`, so a trial stopped
    #: three days early still gets the grace agreed on the day it opened rather than
    #: whatever the setting says now. Re-frozen at `ended_at + grace` when it ends without
    #: a sale, and NULL FOR EVER once it converted: a client who bought keeps their leads,
    #: calls and transcripts, because that is the value they just built and one of those
    #: callers may be waiting for a call back.
    erase_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Stamped when the sweep has FILED the tenant erasure (`compliance/tenant_erasure.py`),
    #: which is what makes the sweep idempotent — the erasure itself is executed and
    #: certified by the machinery that already exists, and nothing here erases anything.
    erasure_filed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: When the client was emailed that the trial started, and that it ends within a day
    #: (D-685). Each is claimed with `WHERE … IS NULL` before the send, so neither email
    #: goes out twice (`apps/workers/trial_notices.py`).
    start_notice_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ending_notice_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The operator who started it. An `admin_users.id`, NOT a `users.id`: the only route
    #: that writes it is admin-realm, so `Principal.user_id` there is an operator, and the
    #: original FK to `users` (a71f3c9e5d84) could not be satisfied by any actor able to
    #: reach the route — every trial start raised a `ForeignKeyViolation` until b2f74a19d3c8
    #: repointed it onto the pattern `organizations.closed_by` already used.
    #: SET NULL rather than RESTRICT: a person leaving must not pin a client's trial
    #: history, and the durable record of who did it is the `audit_log` row written in the
    #: same transaction.
    started_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL")
    )
    #: The test-call minutes this trial carries (D-697). The trial ends at its end date or
    #: when these are used, whichever comes first, and at once when the client pays.
    free_minutes: Mapped[int | None] = mapped_column(Integer)
    #: How the trial began: `signup`, the trial every new account is born with, or
    #: `operator`, a gift an operator gave (`trial_routes.open_trial`). Only a gift trial
    #: waives the month's plan fee and platform fee (founder, 23 Nov 2026). Its own column
    #: rather than `started_by IS NOT NULL`, because that FK goes NULL when the operator's
    #: row is removed and the gift would silently stop counting.
    origin: Mapped[str] = mapped_column(Text, nullable=False, server_default="signup")


class PlatformFeeCharge(PKMixin, TimestampMixin, Base):
    """One client's monthly platform fee for one IST billing month (D-707).

    Issued by `apps/workers/billing.issue_platform_fees` while the ops switch is on, for
    every live client that is not exempt (a free trial, or an operator's waiver). It is a
    SEPARATE PAYMENT, never a wallet debit: nothing here touches `credit_ledger`, and the
    payment that settles it is a row in `monthly_fee_payments`.

    NOT append-only: the three notice stamps are claimed (`WHERE … IS NULL`) before each
    email so none goes twice, and `provider_order_id` is filled once the client asks to
    pay. The amount, the month and the instants are written once by the issuer and nothing
    UPDATEs them; whether it is paid is the payments ledger's answer, never a column here.
    """

    __tablename__ = "monthly_fee_charges"
    __table_args__ = (
        CheckConstraint("period ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="period_shape"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("grace_ends_at > issued_at", name="grace_after_issue"),
        # One fee per client per month, held by the database: two ticks racing on the
        # same tenant-month cannot both issue.
        Index("ux_monthly_fee_charges_tenant_period", "tenant_id", "period", unique=True),
        Index(
            "ux_monthly_fee_charges_order",
            "provider_order_id",
            unique=True,
            postgresql_where=text("provider_order_id IS NOT NULL"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    #: The IST billing month the fee is for, `YYYY-MM`.
    period: Mapped[str] = mapped_column(Text, nullable=False)
    #: The fee as the switch priced it at issue, frozen: a later change to the setting
    #: never re-prices a fee already raised.
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: When outbound calling pauses if the fee is still unpaid: `issued_at` plus the
    #: grace period (`billing/platform_fee.GRACE_PERIOD`).
    grace_ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: The Razorpay order the client's Pay button opened, if any.
    provider_order_id: Mapped[str | None] = mapped_column(String(64))
    issued_notice_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    paused_notice_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PlatformFeePayment(PKMixin, Base):
    """A platform fee that was PAID (D-707). Append-only (hard rule 4).

    Its own ledger rather than a `credit_ledger` entry, because the fee is not calling
    credit: a payment here never moves a wallet balance and the wallet never pays a fee.
    One payment settles one charge (`ux_monthly_fee_payments_charge`), and a provider
    payment id can settle at most one charge, so a redelivered webhook writes nothing.

    `recorded_by` carries no foreign key on purpose: an `ON DELETE SET NULL` would be an
    UPDATE, which this table's trigger refuses. The `audit_log` row written beside a
    manual payment is the durable record of the operator.
    """

    __tablename__ = "monthly_fee_payments"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("method IN ('razorpay', 'manual')", name="method_enum"),
        CheckConstraint("length(btrim(payment_ref)) > 0", name="payment_ref_present"),
        Index("ux_monthly_fee_payments_charge", "charge_id", unique=True),
        Index("ux_monthly_fee_payments_ref", "method", "payment_ref", unique=True),
        Index("ix_monthly_fee_payments_tenant", "tenant_id", "paid_at"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    charge_id: Mapped[UUID] = mapped_column(
        ForeignKey("monthly_fee_charges.id", ondelete="RESTRICT"), nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    #: `razorpay` (the webhook) or `manual` (an operator recording a bank transfer).
    method: Mapped[str] = mapped_column(String, nullable=False)
    #: The provider payment id, or the bank reference an operator typed.
    payment_ref: Mapped[str] = mapped_column(Text, nullable=False)
    recorded_by: Mapped[UUID | None] = mapped_column()
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


# Referenced (not yet modeled — M2): invoices, engine_capacity.


class InvoiceSerialCounter(Base):
    """The last serial issued in one financial year — the ONE platform-wide invoice series
    (`billing/invoice_series.py`).

    A counter row rather than `MAX(serial_no) + 1` over `issued_invoices`, because that
    table is tenant-isolated: under a tenant's session MAX sees only that tenant's rows, so
    two clients would both be handed serial 1. No tenant data lives here, so the table needs
    no tenant policy. Rather than a Postgres SEQUENCE, because `nextval` is not rolled back:
    an issuance that fails after taking a number leaves a gap, and Rule 46(b)/49(b) want a
    CONSECUTIVE series. The upsert that bumps this row holds its lock until the issuing
    transaction ends, and a rollback returns the number.

    A trigger (migration) allows only `last_serial + 1` and no DELETE, so the series cannot
    be wound back to re-issue a number.
    """

    __tablename__ = "invoice_serial_counters"
    __table_args__ = (
        CheckConstraint("financial_year ~ '^[0-9]{2}-[0-9]{2}$'", name="fy_shape"),
        CheckConstraint("last_serial > 0", name="serial_positive"),
    )

    # `26-27` for 1 April 2026 to 31 March 2027, the IST financial year.
    financial_year: Mapped[str] = mapped_column(Text, primary_key=True)
    last_serial: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class IssuedInvoice(PKMixin, Base):
    """A monthly invoice as ISSUED: its number, its date and the document itself, frozen.

    Before this table a statement was only ever derived (`billing/invoice.py`), so nothing
    could remember "the 123rd invoice of this financial year". An issued document must not
    change afterwards — a later setting (a GSTIN entered, an address changed) or a late
    ledger row would otherwise re-render a document the client already filed — so the whole
    document is kept as issued in `document`, and the reader returns it verbatim.

    Append-only (hard rule 4). A correction is a new document (a credit note once
    registered), never an edit of this row.
    """

    __tablename__ = "issued_invoices"
    __table_args__ = (
        CheckConstraint("month ~ '^[0-9]{4}-(0[1-9]|1[0-2])$'", name="month_shape"),
        CheckConstraint("financial_year ~ '^[0-9]{2}-[0-9]{2}$'", name="fy_shape"),
        CheckConstraint("serial_no > 0", name="serial_positive"),
        # Rule 46(b) / 49(b): at most sixteen characters of letters, digits, '-' and '/'.
        CheckConstraint("invoice_number ~ '^[A-Za-z0-9/-]{1,16}$'", name="number_shape"),
        CheckConstraint("document_type IN ('invoice', 'tax_invoice')", name="document_type_enum"),
        # One document per client-month, one serial per financial year, one number ever.
        Index("ux_issued_invoices_tenant_month", "tenant_id", "month", unique=True),
        Index("ux_issued_invoices_fy_serial", "financial_year", "serial_no", unique=True),
        Index("ux_issued_invoices_number", "invoice_number", unique=True),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    month: Mapped[str] = mapped_column(Text, nullable=False)  # 'YYYY-MM' (IST)
    financial_year: Mapped[str] = mapped_column(Text, nullable=False)
    serial_no: Mapped[int] = mapped_column(Integer, nullable=False)
    invoice_number: Mapped[str] = mapped_column(Text, nullable=False)
    document_type: Mapped[str] = mapped_column(Text, nullable=False)
    issued_at: Mapped[datetime] = mapped_column(nullable=False)
    # The document as `build_invoice` returned it at issue, money as exact decimal strings.
    document: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
