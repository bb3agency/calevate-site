"""Tenancy & identity (DATA-MODEL §2).

organizations is the tenant root: its RLS policy matches on `id`, every other
tenant table matches on `tenant_id`. Enums are TEXT + CHECK (mirroring the Pydantic
enums, DATA-MODEL §10) — cheaper to evolve than native PG enums.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from calevate_shared.engine import LLM_MODEL_NAMES
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from apps.api.agents.models import (
    TURN_SILENCE_MAX_MS,
    TURN_SILENCE_MIN_MS,
    call_setting_checks,
)
from apps.api.core.rbac import ADMIN_ROLES as RBAC_ADMIN_ROLES
from apps.api.db.base import Base, PKMixin, TimestampMixin

#: How many calls one client may have at once (F7, 12 Oct 2026): an operator's choice in this
#: range, or NULL for Calevate's default (`tenancy/call_lines`). Migration e7c3a1f9d2b4.
CALL_LINES_MIN = 1
CALL_LINES_MAX = 50

#: How many engine agents an operator may record for one client's workspace
#: (`tenant_engine_workspaces.agent_allowance`, migration c3a9f5e2b7d1); the upper bound is
#: the console default's own.
AGENT_ALLOWANCE_MIN = 1
AGENT_ALLOWANCE_MAX = 1000

#: The highest low-balance warning line a client may set, in rupees. Migration f1a6c3e9d204.
LOW_BALANCE_ALERT_MAX_INR = Decimal("100000.00")

ORG_STATUSES = ("prospect", "onboarding", "active", "suspended", "churned")
# D-34 runs both motions on one product; D-39 puts the column in M1 because tenancy is
# not retrofittable. `self_serve` unlocks the M2 UI.
#
# ⚠ **D-521 ADDED `prepaid` AND MADE IT THE DEFAULT (`DEFAULT_PLAN_TIER` below), WHICH
# SUPERSEDES D-34 ON WHICH MOTION A NEW ACCOUNT IS BORN INTO.** The four names split on
# TWO different questions, and reading them as one ladder is the mistake this comment
# exists to stop:
#
#   * **does this account pay from a wallet?** — `billing/rates.PREPAID_TIERS`, which is
#     `prepaid`, `self_serve` and `trial`. `managed` is the ONLY invoiced tier and it is
#     now something set deliberately for a client genuinely billed on a
#     retainer (a reviewed SQL update; no route sets it), not what a client gets by
#     default;
#   * **did a stranger sign this account up unattended?** — `compliance/service
#     .SELF_SERVE_TIERS`, which is `self_serve` and `trial` and does NOT include
#     `prepaid`. It draws the admin hold queue (`admin/holds.py`), which exists because on
#     that motion the applicant is a stranger. An operator who creates a client has met
#     them, so `prepaid` must not join it.
#
# The two questions had identical answers until D-521, which is why one constant used to
# serve both. `tests/plan_tier_split_test.py` pins the containment that survives it.
#
# D-707 (10 Oct 2026) puts every client on ONE pricing model, prepaid credits, so the
# invoiced `managed` motion is retired: migration `e5a1d706c3f2` moved every `managed`
# account to `prepaid` and nothing writes it any more. It stays in this tuple, and so in
# the CHECK, for ONE release (hard rule 8's two-step): a process not yet redeployed can
# still read it, and the next release narrows the CHECK and deletes the readers.
PLAN_TIERS = ("managed", "prepaid", "self_serve", "trial")

#: The tiers no writer may produce any more (D-707). `admin.service.create_organization`
#: refuses them and `tests/platform_fee_test.py` pins that nothing else writes one.
RETIRED_PLAN_TIERS = ("managed",)

#: What a NEW organisation is born on when no caller names a tier (D-521). Lives here,
#: beside the enum it must be a member of, rather than in `admin/service.py` where it
#: began: `billing.service.plan_tier_of` needs the same value for the row it cannot see,
#: and an admin module is not something the money layer may import. `admin.service`
#: re-exports it, so the name every caller already uses still resolves.
DEFAULT_PLAN_TIER = "prepaid"
#: How an account first paid (D-697): a gateway top-up, a bank transfer an operator credited
#: to the wallet, or "it existed before the rule" (the backfill). A goodwill grant is not one.
#: `operator_conversion` (D-859): an operator converted the trial of an account invoiced
#: outside the wallet, which is paying as surely as one that topped up.
#: `complimentary` (D-890): a super admin made the account paid with no payment behind it.
FIRST_PAID_VIA = (
    "wallet_topup",
    "manual_topup",
    "before_d697",
    "operator_conversion",
    "complimentary",
)
MEMBER_ROLES = ("owner", "staff")
#: RE-EXPORTED, NOT RESTATED. `core/rbac.ROLE_PERMISSIONS` is keyed by these two names and
#: `authn/bootstrap` validates against them; a second literal here is how a role table and
#: the CHECK constraint built from it come to disagree about what a role is called.
ADMIN_ROLES = RBAC_ADMIN_ROLES


class Organization(PKMixin, TimestampMixin, Base):
    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint("slug ~ '^[a-z0-9-]{3,40}$'", name="slug_shape"),
        CheckConstraint(f"status IN {ORG_STATUSES!r}".replace("(", "(", 1), name="status_enum"),
        CheckConstraint(f"plan_tier IN {PLAN_TIERS!r}", name="plan_tier_enum"),
        # How an account first paid (D-697, migration a2f7c4e9d61b), and the two together.
        CheckConstraint(
            f"first_paid_via IS NULL OR first_paid_via IN {FIRST_PAID_VIA!r}",
            name="first_paid_via_enum",
        ),
        CheckConstraint(
            "(first_paid_at IS NULL) = (first_paid_via IS NULL)", name="first_paid_together"
        ),
        # A waiver is a decision with a reason (D-707): the instant and the reason are
        # set and cleared together, and the reason is never blank.
        CheckConstraint(
            "(platform_fee_waived_at IS NULL) = (platform_fee_waiver_reason IS NULL) "
            "AND (platform_fee_waiver_reason IS NULL "
            "OR length(btrim(platform_fee_waiver_reason)) > 0)",
            name="platform_fee_waiver_together",
        ),
        # The account's language-model choice, admitted only from the catalogue.
        # DERIVED from `LLM_MODEL_NAMES`, never retyped (D-104): the frozenset is the
        # source, `sorted` makes the rendered SQL byte-stable across interpreter runs, and
        # a model added to any of the three per-leg Literals therefore changes this
        # constraint in the same edit or it changes neither. NULL is admitted EXPLICITLY
        # because it is the "inherit the platform's model" sentinel, not by the accident
        # that a NULL-returning CHECK passes. Migrations b7d2f10c93ae, then d3a7c81f45be
        # which widened it from the Azure-only list to the whole catalogue — see that
        # revision for why the floor is the catalogue and the policy is in code.
        CheckConstraint(
            f"default_llm_model IS NULL OR default_llm_model IN {tuple(sorted(LLM_MODEL_NAMES))!r}",
            name="default_llm_model_allowed",
        ),
        # An account has a chosen business type or an unconfirmed one, never both (D-722).
        CheckConstraint(
            "unconfirmed_business_type IS NULL OR vertical_template IS NULL",
            name="business_type_chosen_or_unconfirmed",
        ),
        # The account's pause before replying (D-751), in the agents' range.
        CheckConstraint(
            f"default_turn_silence_ms IS NULL OR (default_turn_silence_ms >= {TURN_SILENCE_MIN_MS} "
            f"AND default_turn_silence_ms <= {TURN_SILENCE_MAX_MS})",
            name="default_turn_silence_range",
        ),
        *call_setting_checks("default_"),
        # How many calls this client may have at once (F7); NULL is Calevate's default.
        CheckConstraint(
            f"call_lines IS NULL OR (call_lines >= {CALL_LINES_MIN} "
            f"AND call_lines <= {CALL_LINES_MAX})",
            name="call_lines_range",
        ),
        # The partner programme (D-1055, migration c4d8e1f7a2b6).
        CheckConstraint(
            "partner_code IS NULL OR partner_code ~ '^[a-z2-9]{10}$'", name="partner_code_shape"
        ),
        CheckConstraint(
            "referred_by_tenant_id IS NULL OR referred_by_tenant_id <> id",
            name="not_self_referred",
        ),
        CheckConstraint(
            "caller_memory_attestation_version IS NULL OR caller_memory_attestation_version >= 1",
            name="caller_memory_attestation_version",
        ),
        CheckConstraint(
            "low_balance_alert_inr IS NULL OR (low_balance_alert_inr >= 0 "
            f"AND low_balance_alert_inr <= {LOW_BALANCE_ALERT_MAX_INR})",
            name="low_balance_alert_range",
        ),
        CheckConstraint(
            "jsonb_typeof(core_field_labels) = 'object'", name="core_field_labels_is_object"
        ),
        CheckConstraint("jsonb_typeof(starter_plans) = 'object'", name="starter_plans_is_object"),
        CheckConstraint(
            "jsonb_typeof(lead_stage_labels) = 'object'", name="lead_stage_labels_is_object"
        ),
        CheckConstraint(
            "jsonb_typeof(contact_import_columns) = 'array'",
            name="contact_import_columns_is_array",
        ),
        CheckConstraint(
            "jsonb_typeof(profile_wording) = 'object'", name="profile_wording_is_object"
        ),
    )

    name: Mapped[str] = mapped_column(Text, nullable=False)
    # Immutability enforced by trigger in the migration (slug is in client URLs).
    slug: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="prospect")
    vertical_template: Mapped[str | None] = mapped_column(Text)
    #: WHEN THIS BUSINESS ATTESTED THAT ITS CALLS ARE SAFE TO REMEMBER, and who clicked
    #: (D-513). NULL means they have not, which is every tenant until they do, and
    #: `agents.publishing.set_caller_memory` refuses to switch cross-call memory on
    #: without it.
    #:
    #: ON `organizations` AND NOT ON `agents` because the attested fact is about the
    #: BUSINESS — "these calls do not take health, financial or other sensitive personal
    #: data, and our callers are told we keep notes" — not about one agent. A client with
    #: four agents answers once; four columns would ask four times and let three answers
    #: rot. It is the per-tenant instrument `compliance.caller_memory.
    #: SPDI_REFUSED_VERTICALS` describes itself as a weak proxy for; the proxy stays, as
    #: the belt, because an attestation is a claim and a vertical is a record.
    caller_memory_attested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    caller_memory_attested_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    #: Which `compliance/caller_memory.CALLER_MEMORY_ATTESTATIONS` statement was accepted.
    caller_memory_attestation_version: Mapped[int | None] = mapped_column(SmallInteger)
    # Which motion this org belongs to (D-34/D-39/D-521). NOT a feature flag: it decides
    # whether credits gate dispatch and whether the self-serve screens render. The
    # server default moved `managed` -> `prepaid` with D-521 (migration `a8d3f61c04e7`);
    # it is spelled from the constant so the column and the wizard cannot disagree.
    plan_tier: Mapped[str] = mapped_column(String, nullable=False, server_default=DEFAULT_PLAN_TIER)
    billing_email: Mapped[str | None] = mapped_column(Text)
    # The admin wizard's old intake answer sheet (migration c1f3a7d92b46). NOTHING WRITES
    # OR READS IT since D-695: migration f4c8b2e6a1d9 copied it into `business_profiles`,
    # which is the one home of the business's facts. Kept for one release (hard rule 8's
    # two-step) and as the downgrade's restore target. Staff names and escalation numbers:
    # never log it (hard rule 6).
    intake: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # WHICH LANGUAGE MODEL THIS ACCOUNT'S AGENTS RUN when the agent itself names none —
    # the middle rung of `agent -> organization -> platform`
    # (`agents/llm_models.resolve_llm_model`, migration b7d2f10c93ae).
    #
    # NULL IS THE ANSWER "INHERIT", never "no model": an account that has never chosen
    # runs `Settings.azure_openai_model`, and clearing this column is how a client goes
    # back to it. A `server_default` naming a model would have made every existing account
    # claim a choice nobody made, and would then have to be kept in step with a live
    # console switch — the D-105 defect with a clock attached.
    default_llm_model: Mapped[str | None] = mapped_column(Text)
    # The account's call handling defaults (D-751): the pause before an agent replies, and
    # whether it hangs up when it has finished. NULL follows Calevate's
    # (`agents/call_handling`); an agent's own value wins over both.
    default_turn_silence_ms: Mapped[int | None] = mapped_column(Integer)
    default_end_call_on_finish: Mapped[bool | None] = mapped_column(Boolean)
    # The account's voice settings (F3, F9), each followed by every agent without its own.
    default_nudge_after_seconds: Mapped[int | None] = mapped_column(Integer)
    default_nudge_count: Mapped[int | None] = mapped_column(Integer)
    default_nudge_phrase: Mapped[str | None] = mapped_column(Text)
    default_end_after_silence_seconds: Mapped[int | None] = mapped_column(Integer)
    default_filler_lines: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    default_ambience: Mapped[str | None] = mapped_column(Text)
    default_ambience_volume_pct: Mapped[int | None] = mapped_column(Integer)
    default_opening_wait_ms: Mapped[int | None] = mapped_column(Integer)
    default_reask_after_ms: Mapped[int | None] = mapped_column(Integer)
    default_thinking_delay_ms: Mapped[int | None] = mapped_column(Integer)
    #: How many calls this client may have at once (F7, `tenancy/call_lines`): NULL is
    #: Calevate's default, 2 for a paying client and 1 on a free trial.
    call_lines: Mapped[int | None] = mapped_column(Integer)
    #: The calls at once the client's own voice workspace read back (`sync_engine_call_lines`),
    #: and when. NULL until a sync succeeded. Migration f4c2a8e1b7d3.
    call_lines_applied: Mapped[int | None] = mapped_column(Integer)
    call_lines_applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Where the client wants to be warned that credit is running low, in rupees; NULL is
    #: Calevate's line (the console's `wallet_low_balance_default_inr`). 0 turns the
    #: warning off; the empty-wallet warning is sent whatever this holds.
    low_balance_alert_inr: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    #: The client's own names for the core lead details, core key to shown name
    #: (`lead_fields.clean_core_labels`); `{}` shows the platform's. Display only: the key
    #: and the extraction instruction never change.
    core_field_labels: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: When the one AI naming of those details was taken (`workers/core_labels`); NULL until.
    core_labels_drafted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The business's own names for the lead stages, stage key to shown name
    #: (`crm.lead_definition.clean_stage_labels`); `{}` shows the platform's. Display only:
    #: every rule, count and filter reads the key.
    lead_stage_labels: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: What each contact-file column holds, `[folded header, role]` pairs newest last, role
    #: `phone`, `name`, `detail` or `skip` (`crm.import_columns`); `[]` until the first import.
    contact_import_columns: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    #: Each ready-made job's steps rewritten for this business (`agents/starter_plans`);
    #: `{}` shows the platform's.
    starter_plans: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: The business profile's labels, hints and examples written for this business
    #: (`tenancy/profile_wording`); `{}` shows the neutral wording.
    profile_wording: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    # MAY THIS ACCOUNT'S `staff` MEMBERS CURATE KNOWLEDGE — the owner-controlled half of
    # the founder's decision ("give the staff perms allowing option to owner"). FALSE for
    # every account until that account's own owner turns it on, which is why the migration
    # needs no backfill and changes nothing in any live account.
    #
    # IT GRANTS EXACTLY ONE CAPABILITY AND IS READ IN EXACTLY ONE PLACE:
    # `kb/curation.py::may_curate_knowledge`, behind `requires_kb_curation()`. It is NOT a
    # role, NOT a permission and NOT "staff are owners now" — `ROLE_PERMISSIONS["staff"]`
    # is untouched by it, so every other `requires(...)` in the tree answers for a staff
    # member exactly as it did before. Grepping that one dependency name shows the whole
    # reach of this column, which is the property a reader needs and a boolean on a role
    # table could not have given them.
    #
    # Written only by `PUT /v1/kb/staff-curation` (`org:manage`, so owner-only), audited
    # as `organization.staff_kb_curation_set`. Flipping a permission switch is itself a
    # mutation, so D-22 refuses an impersonating admin there like any other.
    staff_may_curate_knowledge: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false()
    )
    #: The owner's once-a-day summary (D-944), off until they turn it on; and the IST day the
    #: last one was claimed for, compare-and-set by `workers/owner_digest` so a doubled tick
    #: sends one summary.
    owner_digest_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false()
    )
    owner_digest_sent_on: Mapped[date | None] = mapped_column(Date)
    #: When it goes (D-1048): `evening` at 20:58 IST with the day so far, or `morning` at
    #: 08:00 IST with the day before. The claim above keys on the day summarised, so moving
    #: between the two never sends one day twice.
    owner_digest_slot: Mapped[str] = mapped_column(Text, nullable=False, server_default="evening")
    #: THE ACCOUNT'S OUTBOUND IS SERVICE/TRANSACTIONAL, AND THE GATE ENFORCES IT (D-624).
    #:
    #: ⚠ **THIS COLUMN EXISTS BECAUSE A BACKSTOP WAS REMOVED, AND IT IS THE ONLY THING THAT
    #: REPLACES IT.** `compliance/service.py`'s consent check is deliberately permissive —
    #: *"ABSENCE IS NOT A REFUSAL, and that asymmetry is the whole design"* — because most
    #: dialable leads legitimately have no `consent_ledger` row (a number typed in by staff,
    #: a CSV import, a caller who rang US), and refusing all of them would be met as an
    #: outage rather than a rule. That was the right default while a client's DLT PE/TM
    #: registration stood behind it: the registration, not the ledger, was what separated a
    #: relationship call from a cold list.
    #:
    #: An account whose outbound is sold and classified as SERVICE/TRANSACTIONAL has no such
    #: registration behind it. Its whole position is that it calls the client's own existing,
    #: consenting customers about those customers' own bookings and orders — a classification
    #: TRAI's promotional/transactional distinction turns on. Under the permissive default
    #: that position is an INTENTION: nothing stops a client with a quiet month uploading a
    #: prospect list, and the first anyone would know is a complaint, under a rule
    #: (TCCCPR Reg 25(6)) that disconnects "all telecom resources of the sender" and
    #: blacklists for up to two years.
    #:
    #: So on this account absence of an affirmative, unexpired `granted` consent row REFUSES
    #: the dial. It does not merely warn: a warning on a campaign nobody reads is the
    #: intention again with extra steps.
    #:
    #: **DEFAULT FALSE, AND THAT IS NOT TIMIDITY.** Flipping the global default would change
    #: the answer for every existing account at once — the exact "outage rather than a rule"
    #: the permissive comment warns about — and the accounts that need this are the ones
    #: SOLD on the service/transactional footing, which is a commercial fact about an
    #: account and not a property of the software. `docs/evidence/
    #: dlt-roles-and-operating-model-2026-09-18.md` addendum 2 carries the reasoning.
    outbound_requires_consent: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false()
    )
    #: THE TWO CALL NOTICES, ONE SWITCH EACH FOR THE WHOLE ACCOUNT (D-1021, founder,
    #: 19 Nov 2026). Whether every call of this client, inbound and outbound, on every agent,
    #: Inbound line and campaign, opens by saying it is an AI and that it is recorded. Two
    #: switches, not one: separate obligations under separate regimes (D-163). The words
    #: follow the call's direction (each opening says them in its own words,
    #: `workers/opening_notices`); the switches do not. Read only through
    #: `compliance/call_notices`; written only by `agents/publishing.set_account_notices`.
    #: Neither reaches the truthful answer to a caller who asks (hard rule 5).
    notice_ai_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    notice_recording_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false()
    )
    #: Moves on every flip of either switch, so the opening rewrite each flip queues is new
    #: work rather than a duplicate of an earlier flip's to the same state (off, on, off).
    notice_generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    #: Send a caller who booked one "save our number" WhatsApp (D-746). Off by default.
    save_number_message_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false()
    )
    #: E.164 numbers the account rings for test calls; cleared when the account closes.
    test_numbers: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    created_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    deleted_at: Mapped[datetime | None]
    #: THE GRACE WINDOW BETWEEN "CLOSED" AND "ERASED" (D-538, migration e6c1a49d2f70).
    #:
    #: The founder's delete button is *close now, erase after a grace period, undo during
    #: it*, so these four columns are the deadline that sits between `status = 'churned'`
    #: (the relationship ended, nothing is destroyed) and `deleted_at` (the tenant erasure
    #: ran and the caller data is gone). `tenancy/closure.py` is the only writer.
    #:
    #: The nesting is a database fact, not a convention: three CHECKs in that migration
    #: hold `deleted_at` => no `erase_after`, `erase_after` => `closed_at`, and
    #: `closed_at` => `churned`. Reading any one of the three columns therefore answers a
    #: strictly narrower question than the one before it.
    #:
    #: `erase_after` NULL on a closed account is a real and intended state — it is what an
    #: UNDO leaves behind, and it is also how an account closes with its records kept.
    closed_at: Mapped[datetime | None]
    erase_after: Mapped[datetime | None]
    #: When the hourly erasure sweep last tried to file this account, and how many ticks
    #: in a row it failed. The sweep orders by the stamp, so an account it keeps failing
    #: on goes behind the ones it has not tried instead of holding its bounded batch.
    erasure_sweep_attempted_at: Mapped[datetime | None]
    erasure_sweep_failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    closure_reason: Mapped[str | None] = mapped_column(Text)
    closed_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL")
    )
    #: WHEN THIS ACCOUNT FIRST PAID, and how (D-697, migration a2f7c4e9d61b). NULL until
    #: then. Written once, by `billing/first_payment.record_first_payment` only, in the
    #: transaction that credits the payment. It ends a free trial, unlocks KYC, numbers and
    #: live calling, and is what owes the account its own voice workspace
    #: (`first_payment.PAID_TENANT_SQL`). `before_d697` marks an account that existed
    #: before the rule and keeps what it had.
    first_paid_at: Mapped[datetime | None]
    first_paid_via: Mapped[str | None] = mapped_column(Text)
    #: Why a super admin made the account paid without a payment, in their words (D-890).
    #: On the row, because `audit_log` keeps who and what but not the words; set only with
    #: `first_paid_via = 'complimentary'`.
    first_paid_reason: Mapped[str | None] = mapped_column(Text)
    #: THE PARTNER PROGRAMME (D-1055, migration c4d8e1f7a2b6). `partner_code` is the code in
    #: this account's partner link, minted when the owner first asks for the link
    #: (`billing/referrals.ensure_partner_code`). `referred_by_tenant_id` is the account whose
    #: code was given when this one signed up, written once in the birth transaction; its
    #: first payment owes that account the reward (`billing/referrals.owe_referral_reward`).
    partner_code: Mapped[str | None] = mapped_column(Text, unique=True)
    referred_by_tenant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL")
    )
    #: THE MONTHLY PLATFORM FEE WAIVER (D-707, migration e5a1d706c3f2). An operator may
    #: excuse one client from the platform-wide fee, with a reason; the three columns are
    #: set and cleared together (a CHECK holds it) and every change writes an audit row
    #: (`billing/platform_fee.set_waiver`). NULL `platform_fee_waived_at` means the client
    #: pays the fee whenever the switch is on.
    platform_fee_waived_at: Mapped[datetime | None]
    platform_fee_waiver_reason: Mapped[str | None] = mapped_column(Text)
    platform_fee_waived_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL")
    )
    #: When D-707's migration moved this account off the invoiced (`managed`) motion onto
    #: prepaid credits. NULL for every account that was never invoiced. Invoices for the
    #: months before it are still rendered from the retainer terms in effect then; the
    #: migration's downgrade reads it to put exactly these accounts back.
    moved_to_credits_at: Mapped[datetime | None]
    #: THE BUSINESS TYPE THIS ACCOUNT WAS GIVEN WITHOUT ANYBODY CHOOSING IT (D-722,
    #: migration d7a3c91e5b20). Until 11 Oct 2026 the operator wizard and signup pre-selected
    #: `clinic`, and nothing recorded whether it was chosen, so every clinic account then was
    #: moved here and its `vertical_template` cleared: the account runs on the neutral core
    #: lead fields until an operator confirms a type (`admin/business_type.confirm`). Kept,
    #: not dropped, because the caller-memory refusal still reads it (`caller_memory`):
    #: an unconfirmed clinic is refused memory exactly as a confirmed one is.
    unconfirmed_business_type: Mapped[str | None] = mapped_column(Text)
    #: The AI's one suggestion for an unconfirmed account (`workers/business_type`), with a
    #: short reason, shown beside the operator's "Confirm business type" prompt. A suggestion
    #: changes nothing until an operator confirms it.
    suggested_business_type: Mapped[str | None] = mapped_column(Text)
    suggested_business_type_reason: Mapped[str | None] = mapped_column(Text)
    business_type_suggested_at: Mapped[datetime | None]


class ReservedSlug(Base):
    __tablename__ = "reserved_slugs"

    slug: Mapped[str] = mapped_column(Text, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class User(PKMixin, TimestampMixin, Base):
    """Global identity (crosses tenants via memberships) — NOT tenant-scoped."""

    __tablename__ = "users"

    # NOTHING WRITES THIS ANY MORE (D-177), and nothing reads it. Step 1 of hard rule 8's
    # two-step deprecation: the writers went with Clerk, the column stays one more release
    # so the rows Clerk created are still identifiable if a question about them arrives.
    # Recorded in `scripts/check_wiring.UNWIRED_BASELINE`, which is where this repo tracks
    # a column with no toucher and what closes it — step 2 is the DROP migration.
    clerk_user_id: Mapped[str | None] = mapped_column(Text, unique=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(Text)  # E.164
    # When this mobile number was confirmed by a code sent to it. NULL for every number
    # today: an invitation or the person's own typing (D-976, `authn/mobile_number.py`)
    # stores it unconfirmed, and changing the number clears this. Nothing may depend on it
    # until the WhatsApp code step that sets it exists.
    phone_verified_at: Mapped[datetime | None]
    # Re-checked by the auth guard on EVERY request (BACKEND-PATTERNS §7): a cached
    # session must not outlive a deactivation. It is also the client realm's whole
    # liveness rule for `authn/subjects.py`, so signing in and staying signed in agree
    # about what "active" means.
    deactivated_at: Mapped[datetime | None]
    # When this mailbox was proved (D-170). Set by the `email_verify` OTP round trip, or
    # directly on invitation redemption — possession of a token emailed to the address IS
    # the proof, which is why redemption needs no address comparison at all.
    email_verified_at: Mapped[datetime | None]


class Membership(PKMixin, TimestampMixin, Base):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id"),
        CheckConstraint(f"role IN {MEMBER_ROLES!r}", name="role_enum"),
    )

    # No `index=True` on `tenant_id`: UNIQUE(tenant_id, user_id) leads with it. This
    # table's RLS policy is the asymmetric `tenant_id = ... OR user_id = ...`, so both
    # arms of the BitmapOr still need an index and both still have one — the tenant arm
    # from the unique constraint, the user arm from `ix_memberships_user_id` below,
    # which is NOT redundant and must stay (b9e5d2c74a18).
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # staff: no billing.*, no org settings, no raw (unredacted) transcripts
    role: Mapped[str] = mapped_column(String, nullable=False)


class Invitation(PKMixin, TimestampMixin, Base):
    """Single-use, 72h, hash-at-rest; burned on accept (CAS on used_at IS NULL)."""

    __tablename__ = "invitations"
    __table_args__ = (CheckConstraint(f"role IN {MEMBER_ROLES!r}", name="role_enum"),)

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    email: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, unique=True, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        server_default=func.now() + func.make_interval(0, 0, 0, 0, 72), nullable=False
    )
    used_at: Mapped[datetime | None]
    created_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    #: WHEN THE LINK WAS LAST PUT IN SOMEBODY'S INBOX, and how many times (D-538).
    #:
    #: A resend ROTATES this row's token rather than minting a second invitation, so these
    #: two count sends of one key rather than keys. They are the rate limiter's clock and
    #: the console's "last sent 4 minutes ago, 3 times" line, and they are one fact on
    #: purpose: a screen reading a different value from the limiter tells an operator to
    #: wait when they need not, or worse, the reverse.
    last_sent_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    send_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    #: The invitee's name and mobile as the operator typed them on the new-client form
    #: (D-695). Used once, when the invitation is accepted, to fill the new `users` row;
    #: a name the invitee types at acceptance wins. PII: never logged (hard rule 6).
    invitee_name: Mapped[str | None] = mapped_column(Text)
    invitee_phone: Mapped[str | None] = mapped_column(Text)


#: The setup wizard's steps, in the order the wizard asks them (D-695). One topic each.
PROFILE_STEPS = (
    "hours",
    "branches",
    "services",
    "faqs",
    "staff",
    "booking",
    "contacts",
    "languages",
)


class BusinessProfile(PKMixin, TimestampMixin, Base):
    """THE business's own facts, one row per client (D-695, migration f4c8b2e6a1d9).

    The single source of what every agent of this client says about the business: the
    [T0 FACTS] block of every agent is compiled from it (`agents/t0.py`), the after-hours
    flag and the handover rota are judged against its hours, and its languages are the
    reply languages a NEW agent starts with (D-815). The client fills it in a skippable
    setup wizard and edits
    it later under Settings; an operator edits it through view-as.

    `hours` maps a weekday to `{"opens", "closes"}` or to null. Null is CLOSED; an absent
    day is NOT ANSWERED YET. The agent says different things about the two.

    Escalation contacts are not here: they are `business_contacts`, rows an agent's
    handover list points at. Phone numbers never enter the prompt.
    """

    __tablename__ = "business_profiles"
    __table_args__ = (
        UniqueConstraint("tenant_id", name="uq_business_profiles_tenant"),
        CheckConstraint("jsonb_typeof(hours) = 'object'", name="ck_business_profiles_hours"),
        CheckConstraint(
            "jsonb_typeof(branches) = 'array' AND jsonb_typeof(services) = 'array' "
            "AND jsonb_typeof(faqs) = 'array' AND jsonb_typeof(staff) = 'array'",
            name="ck_business_profiles_lists",
        ),
        CheckConstraint(
            "jsonb_typeof(setup_steps) = 'object'", name="ck_business_profiles_setup_steps"
        ),
        CheckConstraint("jsonb_typeof(facts) = 'array'", name="ck_business_profiles_facts"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    hours: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    branches: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    #: Prices are digit STRINGS inside each item (hard rule 7): what the agent reads out is
    #: exactly what the client typed.
    services: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    faqs: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    staff: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    booking_rules: Mapped[str | None] = mapped_column(Text)
    #: The business's other facts, `[{slot, label, value}]` (`business_profile.BusinessFact`):
    #: the ones its business type asks for (`verticals.json` `facts`) and any the owner names.
    facts: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    #: Every language the business serves, primaries included: the reply languages an agent
    #: CREATED from now on starts with (D-815). An existing agent keeps its own list.
    languages: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    #: Setup wizard progress: `{step: "done" | "skipped"}`. A step that is absent has not
    #: been reached. Server-side so it follows the client across devices.
    setup_steps: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    setup_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    setup_dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: What the D-695 data migration could not merge when a client's agents disagreed —
    #: the value kept and the values set aside, per field. Written by that migration only,
    #: shown to operators, never to the client.
    merge_notes: Mapped[list[Any] | None] = mapped_column(JSONB)
    updated_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))


class BusinessContact(PKMixin, TimestampMixin, Base):
    """One person who can take a call the agents hand over (D-695).

    The client's roster, kept once for the whole business. Each agent's handover list
    (`agent_handoff_members`) is an ordered SELECTION from these rows, so an agent can put
    callers through to a subset. Deleting a contact removes it from every agent's list.
    """

    __tablename__ = "business_contacts"
    __table_args__ = (
        CheckConstraint("position >= 0", name="ck_business_contacts_position"),
        CheckConstraint("length(btrim(label)) > 0", name="ck_business_contacts_label_nonempty"),
        # Doubled with the Pydantic pattern because this number is dialled.
        CheckConstraint(
            r"phone_e164 ~ '^\+[1-9][0-9]{7,18}$'", name="ck_business_contacts_phone_e164"
        ),
        # DEFERRED so one save can swap two contacts' numbers.
        UniqueConstraint(
            "tenant_id",
            "phone_e164",
            name="uq_business_contacts_phone",
            deferrable=True,
            initially="DEFERRED",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    #: PII (hard rule 6): a member of the client's staff, often on a personal mobile.
    phone_e164: Mapped[str] = mapped_column(Text, nullable=False)
    #: When they can be reached, in the client's words. Never parsed into a schedule.
    note: Mapped[str | None] = mapped_column(Text)


class AdminUser(PKMixin, TimestampMixin, Base):
    """The operator allowlist. Separate realm, separate session — NOT tenant-scoped."""

    __tablename__ = "admin_users"
    __table_args__ = (CheckConstraint(f"role IN {ADMIN_ROLES!r}", name="role_enum"),)

    # Unwritten and unread since D-177, exactly as `User.clerk_user_id` — same two-step,
    # same baseline entry, same DROP migration closes both.
    clerk_user_id: Mapped[str | None] = mapped_column(Text, unique=True)
    # The address an operator signs in with, and the address the bootstrap link is mailed
    # to (D-171). Nullable because Clerk-era rows have none. UNIQUE on
    # `lower(email)` via an expression index in the migration — SQLAlchemy cannot express
    # that as a column constraint, which is why it is `op.execute`'d there rather than
    # declared here; `check_metadata_columns` compares COLUMNS, and the index is asserted
    # by `tests/authn_bootstrap_test.py` reaching it through `resolve_by_email`.
    email: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str | None] = mapped_column(Text)
    role: Mapped[str] = mapped_column(String, nullable=False, server_default="operator")
    #: WHEN THIS OPERATOR ACCOUNT STOPPED BEING ONE. NULL = live; set = revoked, and every
    #: identity read in the admin realm carries `AND deactivated_at IS NULL`
    #: (`authn/subjects._ADMIN_SELECT`, `core/auth._load_admin_principal`).
    #:
    #: THIS COLUMN REVERSES A STATED POSITION AND THE REVERSAL IS THE POINT.
    #: `authn/subjects.py` argued that the admin realm's liveness rule is ROW PRESENCE and
    #: that adding a `deactivated_at` would be "a second way to express the same fact".
    #: That argument rested on a premise the schema does not support: EIGHT tables
    #: reference `admin_users` with `ON DELETE RESTRICT` — `first_campaign_reviews`,
    #: `kyc_records`, `platform_secrets`, `platform_settings`, `preference_scrub_runs`,
    #: `qa_call_samples`, `tenant_feature_flags`, `whatsapp_alert_optin_ledger` — so the
    #: DELETE that was supposed to be the removal mechanism raises a foreign-key violation
    #: for any operator who has ever approved a campaign, verified a KYC record, installed
    #: a credential or reviewed a call. In other words it worked only for operators nobody
    #: needed to remove. Those references are evidence about who decided what, and they
    #: are the reason the row must survive its account.
    #:
    #: So there is still ONE way to say "this person may not sign in", and this is it; the
    #: uniformity `subjects.py` cares about is preserved where it was actually promised —
    #: in the RETURN TYPE, where `load_subject` answers `None` for absent, deleted and
    #: deactivated alike and no caller can tell which. It is the same shape `users` has
    #: carried since 769a9152cb06, which is what makes the two realms readable side by side.
    deactivated_at: Mapped[datetime | None]
    #: The operator's own "Stay signed in" switch (D-766). On, their second-factor-complete
    #: sessions take the client realm's bounds and a persistent cookie
    #: (`authn/sessions.session_policy`). Written only by `authn/stay_signed_in.py`.
    stay_signed_in: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())


class TenantEngineWorkspace(PKMixin, TimestampMixin, Base):
    """The tenant's own ThinnestAI customer workspace (D-693; migration d93b6f2a4c18).

    ONE ROW PER TENANT. `external_ref` is OUR reference, sent as the customer's `externalId`,
    so provisioning finds a workspace it already made before creating one
    (`api-reference/customers/list-customers.md:20-30`). `workspace_id` is the vendor's `org_`
    id once it exists; `tenancy/engine_workspace.workspace_for_tenant` answers it only while
    `status = 'active'`, and nothing ever falls back to our developer workspace for a client
    resource. The `business_*` columns are the workspace's business-details application as
    last read (`phone-numbers/get-business-details.md:412-470`); the vendor is the truth.
    """

    __tablename__ = "tenant_engine_workspaces"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'active', 'plan_limit', 'failed', 'offboarding', 'deleted')",
            name="status_enum",
        ),
        CheckConstraint(
            "business_status IS NULL OR business_status IN ('none', 'draft', 'submitted', "
            "'accepted', 'rejected', 'suspended', 'expired', 'unknown')",
            name="business_status_enum",
        ),
        CheckConstraint(
            "workspace_id IS NULL OR workspace_id ~ '^org_[^@[:space:]]{1,120}$'",
            name="workspace_id_shape",
        ),
        CheckConstraint(
            "status <> 'active' OR workspace_id IS NOT NULL", name="active_has_workspace"
        ),
        CheckConstraint("external_ref ~ '^[A-Za-z0-9._:-]{1,128}$'", name="external_ref_shape"),
        CheckConstraint(
            "last_error_code IS NULL OR char_length(last_error_code) <= 64",
            name="error_code_bounded",
        ),
        CheckConstraint(
            "business_review_note IS NULL OR char_length(business_review_note) <= 2000",
            name="review_note_bounded",
        ),
        CheckConstraint(
            "studio_error_code IS NULL OR char_length(studio_error_code) <= 64",
            name="studio_error_code_bounded",
        ),
        CheckConstraint(
            "own_model_error_code IS NULL OR char_length(own_model_error_code) <= 64",
            name="own_model_error_code_bounded",
        ),
        CheckConstraint(
            "(retention_days IS NULL OR retention_days >= 1) "
            "AND (retention_plan_days IS NULL OR retention_plan_days >= 1)",
            name="retention_days_positive",
        ),
        CheckConstraint(
            "retention_error_code IS NULL OR char_length(retention_error_code) <= 64",
            name="retention_error_code_bounded",
        ),
        CheckConstraint(
            f"agent_allowance IS NULL OR (agent_allowance >= {AGENT_ALLOWANCE_MIN} "
            f"AND agent_allowance <= {AGENT_ALLOWANCE_MAX})",
            name="agent_allowance_range",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, unique=True
    )
    engine: Mapped[str] = mapped_column(Text, nullable=False)
    external_ref: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    workspace_id: Mapped[str | None] = mapped_column(Text, nullable=True, unique=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'"))
    last_error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    provisioned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    business_status: Mapped[str | None] = mapped_column(Text, nullable=True)
    business_can_rent: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    business_review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    business_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    business_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    business_document_id: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True), nullable=True)
    #: Our Cartesia key confirmed on in this workspace (D-717, migration e9b2c7d4a1f3); the
    #: last read of its `GET /byok` that matched; our code for the last failure.
    studio_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    studio_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    studio_error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The same three for our Google (LLM) key, D-764, migration a4c8e1f6b2d9.
    own_model_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    own_model_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    own_model_error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The `callRetentionDays` last confirmed on this workspace, the plan's ceiling read with
    #: it (`planRetentionDays`), when, and our code for the last failure (migration
    #: e4b7d2a9c160).
    retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retention_plan_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retention_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retention_error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: How many engine agents the vendor lets THIS workspace hold, once raised on request;
    #: None means the console's `thinnest_agents_per_workspace` (migration c3a9f5e2b7d1).
    #: Read only through `agents/workspace_slots.workspace_agent_allowance`.
    agent_allowance: Mapped[int | None] = mapped_column(Integer, nullable=True)


#: Why a run of the business copy did not write new copy (D-827). The copy on file stays in
#: use in every case.
BUSINESS_COPY_STOP_REASONS: tuple[str, ...] = (
    "allowance_used_up",
    "ai_paused",
    "inputs_unchanged",
    "provider_unavailable",
    "answer_unusable",
    "account_closed",
)
#: What asked for a run: account creation, the owner through Pip, the 15-day check, an
#: operator, the owner's first brief in "Meet your agent" (D-855), or a change to what the
#: copy is written from (`tenancy/business_copy.queue_on_change`).
BUSINESS_COPY_TRIGGERS: tuple[str, ...] = (
    "signup",
    "refresh",
    "scheduled",
    "operator",
    "first_run",
    "changed",
)


class BusinessCopy(PKMixin, TimestampMixin, Base):
    """One client's business-tailored examples and suggestions, written by AI (D-827).

    `generated` is the validated `tenancy.business_copy.GeneratedCopy` and holds only the
    AI's own text: placeholders and suggestions are shown where the client has typed
    nothing, so replacing this row never replaces a client's words. The other columns are
    the last run's bookkeeping (migration e4b7c2d9a183).
    """

    __tablename__ = "business_copies"
    __table_args__ = (
        UniqueConstraint("tenant_id", name="uq_business_copies_tenant"),
        CheckConstraint(
            "generated IS NULL OR jsonb_typeof(generated) = 'object'", name="generated_is_object"
        ),
        CheckConstraint(
            f"stop_reason IS NULL OR stop_reason IN {BUSINESS_COPY_STOP_REASONS!r}",
            name="stop_reason_enum",
        ),
        CheckConstraint(
            f"last_trigger IS NULL OR last_trigger IN {BUSINESS_COPY_TRIGGERS!r}",
            name="last_trigger_enum",
        ),
        CheckConstraint("cost_inr IS NULL OR cost_inr >= 0", name="cost_not_negative"),
        CheckConstraint(
            "inputs_hash IS NULL OR inputs_hash ~ '^[0-9a-f]{64}$'", name="inputs_hash_hex"
        ),
        CheckConstraint(
            "prompt_version IS NULL OR prompt_version > 0", name="prompt_version_positive"
        ),
        CheckConstraint(
            f"generated_trigger IS NULL OR generated_trigger IN {BUSINESS_COPY_TRIGGERS!r}",
            name="generated_trigger_enum",
        ),
        CheckConstraint(
            "last_problems IS NULL OR jsonb_typeof(last_problems) = 'array'",
            name="last_problems_is_array",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    generated: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    #: The BCP-47 tag the caller-facing example lines are written in.
    language: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: sha256 of what the copy in use was written from (`business_copy.inputs_hash`).
    inputs_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The worker's `PROMPT_VERSION` the copy in use was written under; NULL for a copy from
    #: before it was recorded (version 3 or older). A copy behind the current version is
    #: re-judged at once, not 15 days later (`workers/business_copy.upgrade_business_copies`).
    prompt_version: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: What the run that wrote the copy in use was metered at, and whether it was ours.
    #: Unscaled NUMERIC: the ledger's products carry more places than any fixed scale.
    cost_inr: Mapped[Decimal | None] = mapped_column(Numeric, nullable=True)
    absorbed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    #: Set while a run holds the row; a claim older than `business_copy.CLAIM_TTL` is stale.
    running_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_trigger: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stop_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: An operator's override of the AI's capability verdicts and the verdicts it replaced
    #: (`admin/capability_overrides.py`, migration a9d3f6c2e8b1).
    capability_overrides: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    #: Who asked for the run that wrote the copy in use (`last_trigger` is the last run's,
    #: which may have written nothing). NULL for a copy from before it was recorded.
    generated_trigger: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The last run's problems as `path: rule`, never the answer's text: why it stopped
    #: (`answer_unusable`) or what the stored copy left out. NULL after a clean run.
    last_problems: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)


#: A client's request for more calls at once (`tenancy/call_line_requests`, migration
#: e3b8d1f6a924): open until an operator raises the lines (`done`) or declines it.
CALL_LINE_REQUEST_STATUSES = ("open", "done", "declined")
#: The client's note and the operator's decline reason are one short sentence each.
CALL_LINE_REQUEST_TEXT_MAX = 280


class CallLineRequest(PKMixin, TimestampMixin, Base):
    """One "Need more? Ask us." from a client. At most one is open per client, held by a
    unique partial index rather than a read-then-insert, so a double tap cannot open two."""

    __tablename__ = "call_line_requests"
    __table_args__ = (
        CheckConstraint(f"status IN {CALL_LINE_REQUEST_STATUSES!r}", name="status_enum"),
        CheckConstraint(
            f"lines_at_request >= {CALL_LINES_MIN} AND lines_at_request <= {CALL_LINES_MAX}",
            name="lines_at_request_range",
        ),
        CheckConstraint(
            f"wanted_lines IS NULL OR (wanted_lines > lines_at_request "
            f"AND wanted_lines <= {CALL_LINES_MAX})",
            name="wanted_lines_range",
        ),
        CheckConstraint(
            f"note IS NULL OR char_length(note) BETWEEN 1 AND {CALL_LINE_REQUEST_TEXT_MAX}",
            name="note_length",
        ),
        CheckConstraint(
            f"decline_reason IS NULL OR char_length(decline_reason) BETWEEN 1 AND "
            f"{CALL_LINE_REQUEST_TEXT_MAX}",
            name="decline_reason_length",
        ),
        CheckConstraint("(status = 'open') = (resolved_at IS NULL)", name="resolved_when_closed"),
        CheckConstraint(
            "(status = 'done') = (lines_granted IS NOT NULL)", name="granted_when_done"
        ),
        CheckConstraint(
            "(status = 'declined') = (decline_reason IS NOT NULL)", name="reason_when_declined"
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    #: The person who asked; NULL once their user row is gone.
    requested_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    lines_at_request: Mapped[int] = mapped_column(Integer, nullable=False)
    #: NULL: "more", with no number named.
    wanted_lines: Mapped[int | None] = mapped_column(Integer, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="open")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True
    )
    #: The lines in force when an operator's raise closed it.
    lines_granted: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Shown to the client on the bell, in the operator's words.
    decline_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
