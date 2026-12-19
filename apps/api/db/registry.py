"""Imports every model module so Base.metadata is complete.

Alembic's env.py and the RLS coverage guardrail import from here — a model module
missing from this list silently escapes migrations AND the guardrail, so keep it
exhaustive. TENANT_TABLES drives RLS policy creation and the coverage check.
"""

from apps.api.actions import models as actions_models
from apps.api.agents import models as agents_models
from apps.api.announcements import models as announcements_models
from apps.api.api_keys import models as api_keys_models
from apps.api.authn import models as authn_models
from apps.api.billing import models as billing_models
from apps.api.billing import payment_models as billing_payment_models
from apps.api.callbacks import models as callbacks_models
from apps.api.campaigns import models as campaigns_models
from apps.api.campaigns import number_models as campaigns_number_models
from apps.api.compliance import carrier_complaint_models as compliance_carrier_complaint_models
from apps.api.compliance import models as compliance_models
from apps.api.copilot import models as copilot_models
from apps.api.copilot import note_models as copilot_note_models
from apps.api.copilot import pin_models as copilot_pin_models
from apps.api.copilot import plan_models as copilot_plan_models
from apps.api.copilot import routine_models as copilot_routine_models
from apps.api.crm import models as crm_models
from apps.api.db.base import Base
from apps.api.first_run import models as first_run_models
from apps.api.flags import models as flags_models
from apps.api.follow_ups import models as follow_ups_models
from apps.api.forwarding import models as forwarding_models
from apps.api.go_live import models as go_live_models
from apps.api.healer import models as healer_models
from apps.api.ingest import models as ingest_models
from apps.api.insights import models as insights_models
from apps.api.integrations import models as integrations_models
from apps.api.kb import models as kb_models
from apps.api.legal import models as legal_models
from apps.api.notifications import models as notifications_models
from apps.api.ops import models as ops_models
from apps.api.public_api import models as public_api_models
from apps.api.quality import models as quality_models
from apps.api.reliability import models as reliability_models
from apps.api.retrieval import models as retrieval_models
from apps.api.teach import models as teach_models
from apps.api.team_alerts import models as team_alerts_models
from apps.api.tenancy import models as tenancy_models
from apps.api.whatsapp import models as whatsapp_models

__all__ = [
    "APPEND_ONLY_TABLES",
    "TENANT_TABLES",
    "Base",
    "actions_models",
    "agents_models",
    "announcements_models",
    "api_keys_models",
    "authn_models",
    "billing_models",
    "billing_payment_models",
    "callbacks_models",
    "campaigns_models",
    "campaigns_number_models",
    "compliance_carrier_complaint_models",
    "compliance_models",
    "copilot_models",
    "copilot_note_models",
    "copilot_pin_models",
    "copilot_plan_models",
    "copilot_routine_models",
    "crm_models",
    "first_run_models",
    "flags_models",
    "follow_ups_models",
    "forwarding_models",
    "go_live_models",
    "healer_models",
    "ingest_models",
    "insights_models",
    "integrations_models",
    "kb_models",
    "legal_models",
    "notifications_models",
    "ops_models",
    "public_api_models",
    "quality_models",
    "reliability_models",
    "retrieval_models",
    "teach_models",
    "team_alerts_models",
    "tenancy_models",
    "whatsapp_models",
]

# Every table that carries tenant_id and gets the FORCEd tenant_isolation policy.
# organizations is special-cased (policy matches on id).
TENANT_TABLES = [
    "memberships",
    "invitations",
    "agents",
    # ACTIONS feature: a client's saved integration credentials and their agents' in-call
    # tool definitions. Both carry tenant_id and get the FORCEd tenant_isolation policy.
    "integration_credentials",
    "action_tools",
    # D-700: the per-action run log (migration f8b3d6a2c917).
    "action_invocations",
    "campaigns",
    "campaign_contacts",
    "dlt_templates",
    "prompt_versions",
    # What the former owned runtime's agent was supposed to run, and what its worker said it
    # loaded (D-592, migration d4e1c7a09b35). No longer written. Tenant tables because both
    # name one client's agent and carry the digest of that client's own script. Both
    # append-only (see APPEND_ONLY_TABLES).
    "agent_config_versions",
    "agent_config_attestations",
    # Our own call loop's side of `ENGINE=pipecat` (D-1097, migration f7b1d9c3a5e8): what a
    # vendor would hold for us. One agent record per holder with the whole `AgentConfig`, and
    # one row per call, what it says about a person sealed.
    "pipecat_agents",
    "voice_calls",
    # A/B script testing (ROADMAP M3, migration b3c8f27d41ae): the experiment, its two
    # arms, and the arm each call actually ran.
    "prompt_experiments",
    "prompt_experiment_variants",
    "call_variant_assignments",
    "extraction_schemas",
    # A custom business's one AI draft of its lead fields (founder decision 15, migration
    # b4e8d2a61c90): the client's own business details turned into field definitions.
    "lead_field_drafts",
    # Pre-launch test conversations (founder decision 11, migration f7c3a9e15d26): what an
    # agent said to scripted caller lines in the engine's sandbox.
    "agent_test_runs",
    # Tests the owner marked wrong (D-823, migration c7e2a9f4d3b1).
    "agent_test_labels",
    # The facts each agent knows by heart (D-896).
    "agent_hot_facts",
    "agent_voice_notes",
    # Tell my team (D-904): the business's verified team addresses, each agent's triggers,
    # and one delivery row per call and address.
    "team_alert_contacts",
    "team_alert_rules",
    "team_alerts",
    # Follow-ups (D-940, migration f4b8d2a6c913): the journeys, their frozen versions, one
    # lead going through one version, and what happened at each step.
    "follow_ups",
    "follow_up_versions",
    "follow_up_runs",
    "follow_up_run_events",
    # Example-line steps the platform changed for an owner, so the change undoes exactly
    # (migration `d7c2e9a4f6b1`).
    "script_line_changes",
    # Studio agents migration `e5a9c3d7b2f8` put on the pinned voice model, so its downgrade
    # clears exactly those (D-977).
    "studio_voice_model_pins",
    # The teach box and the improvement loop (founder decisions 9 and 11, migration
    # a8d3f6c1e924): taught facts, a teaching under review, rules waiting for an agent's
    # script, and test cases saved from real calls.
    "kb_teachings",
    "kb_facts",
    "agent_rule_proposals",
    "agent_test_cases",
    # A test Pip prepared from a call, waiting for one person to check and save it (D-822,
    # migration b9e4c2d7a316).
    "call_test_case_drafts",
    # The guided questions' decisions and drafted answers (D-893, migration f2a6c8e1d5b9).
    "teach_questions",
    # A client's plan for calling new leads and the leads held for its release (D-716,
    # migration a9c4e2f7d138).
    "lead_call_policies",
    "lead_call_holds",
    "phone_numbers",
    # A stopped client's rented number held until it resumes or is released (D-860,
    # migration e8c4b1d7a352). Not append-only: each row is a small state machine the hold
    # job moves.
    "phone_number_holds",
    "outbound_sender_attestations",
    # Whose connection a bought number is: one identity per tenant, reused for every
    # number after the first (`campaigns/number_models.py`).
    "number_holders",
    "calls",
    "transcript_turns",
    "call_extractions",
    # What the ENGINE reported its own pipeline cost on one call, per turn (migration
    # b7d3e91c4a05). Numbers and a region code, no text — but derived from a tenant's call,
    # so it is isolated like everything else derived from one.
    "call_engine_latency",
    # What the voice platform reported about a call beside its result (migration
    # a5d1c7e93f28): a problem while it was live, or a notice its agent raised.
    "call_engine_signals",
    "leads",
    "lead_events",
    # What the team writes on a lead or one of its calls (W7.2, migration b6d2f8a4c1e7):
    # free prose, so both erasures and the lead retention clock delete it.
    "lead_notes",
    # Per-user-per-tenant Leads-table state (SURFACES §2 saved views, migration
    # a7e2c40d9b53). Tenant-isolated like every other row here; the per-USER half is an
    # explicit `user_id` predicate in `crm.saved_views`, because RLS answers "which
    # tenant" and never "which person".
    "lead_saved_views",
    "usage_events",
    # A leg of one call that could not be honestly priced (D-592, migration a3f1c6e82d47).
    # Tenant data in the sense that matters: it names one client's call and the reason its
    # spend is not on their ledger, and it is read beside `calls_unmetered` on the ops
    # board. Append-only (see APPEND_ONLY_TABLES). No PII by construction — ids, a machine
    # code and prose our former owned-runtime metering authored. No longer written.
    "call_metering_refusals",
    "plans",
    "credit_ledger",
    # The credits ONE purchase created, with that purchase's per-minute rates frozen on
    # them (D-547, migration c9f3a71e58d2). Tenant money, isolated like the ledger it
    # hangs off — and NOT in APPEND_ONLY_TABLES: a debit decrements `credits_remaining`,
    # which is the one thing this table exists to let a wallet do.
    "credit_lots",
    # One-time charges (the onboarding setup fee, migration c7e1a4b90d63). Tenant money:
    # what this client was billed once, read by the invoice.
    "one_time_charges",
    # The monthly platform fee (D-707, migration e5a1d706c3f2): what one client owes for one
    # month, and its paid record. Tenant money. The charge is NOT append-only (its notice
    # stamps are claimed before each email); the payments are (see APPEND_ONLY_TABLES).
    "monthly_fee_charges",
    "monthly_fee_payments",
    # Each monthly invoice as issued, with its serial (`billing/invoice_series.py`). Tenant
    # money and a client's own document. Append-only (see APPEND_ONLY_TABLES).
    "issued_invoices",
    "spend_state",
    # A refund this platform has committed to asking the provider for, written BEFORE the
    # ask (migration c4b8e91d7a05). Tenant money: which of this client's payments is being
    # returned and how much. NOT append-only — a claim whose provider call failed is
    # released, which is why it is here and not in APPEND_ONLY_TABLES.
    "refund_intents",
    # Self-serve top-ups that were STARTED, and what became of them (migration
    # e9b24c73f105). Tenant money-adjacent: which of this client's payment attempts
    # failed, which is still settling, and which became a credit. NOT append-only, and
    # deliberately: it is a CLAIM rather than an assertion of money — the row is UPDATEd
    # from `created` to `captured`/`failed`, it is never summed into a balance, and the
    # append-only record of the money itself is the `credit_ledger` entry the same webhook
    # writes. A lost UPDATE here costs a stale word on a screen; it cannot cost a rupee.
    "topup_attempts",
    # Razorpay objects we created, by tenant (D-699, migration e1a7c93b5d24): an order, a
    # recurring token or a customer id, with what WE asked an order for. Opaque ids and an
    # amount, no PII. Ops-readable (one `FOR SELECT` policy for an UNTENANTED session),
    # because a webhook carries no session and a token event carries no notes, so the
    # receiver resolves the tenant here before it opens one.
    "razorpay_object_routes",
    # A client's auto-recharge preferences and the Razorpay customer/token ids of the
    # method they authorised (D-699). Never a card or UPI detail. Ops-readable for the
    # recharge sweep. NOT append-only: the mandate's state follows Razorpay's token events.
    "auto_recharge_settings",
    # One recharge we started against a mandate, and what became of it (D-699). A claim,
    # not money: the money is the `credit_ledger` top-up the capture writes. Ops-readable
    # for the sweep that times out a charge Razorpay never answered.
    "auto_recharge_charges",
    # A chargeback or dispute against one of this client's payments (D-699), with the
    # credit we held against it. Ops-readable for the admin disputes queue, which lists
    # every client's open disputes. The holds themselves are `credit_ledger` adjustments.
    "payment_disputes",
    # A complaint a phone company forwarded about a call from a client's number (TRAI's UCC
    # process, migration d49804666cb1). Ops-readable for the operator's complaints queue, the
    # carrier sweep and the proof-deadline check. Not append-only: the row follows the
    # complaint from open to a verdict.
    "carrier_complaints",
    # The time-boxed period a client is billed nothing for (D-536, migration a71f3c9e5d84).
    # Tenant data — it names one client's commercial arrangement and the instant their
    # personal data becomes erasable — and every read runs inside `tenant_session`. NOT
    # append-only, and deliberately: it is a STATE row UPDATEd once from `active` to a
    # terminal status, never summed into a balance, and the money a trial produces is
    # metered into `usage_events` exactly as it always was. A lost UPDATE here costs a
    # stale word on a screen and one extra sweep tick; it cannot cost a rupee.
    "tenant_trials",
    "consent_ledger",
    # The CLIENT-side WhatsApp opt-in (migration e6b2d94f31a7): our own customer's owner
    # agreeing to receive hot-lead alerts from the WHYB Voice WABA. Tenant data — it names
    # a person at one client and the number they opted in on — and the read that decides
    # whether `notify_hot_lead_whatsapp` may send runs inside `tenant_session`.
    "whatsapp_alert_optin_ledger",
    # dnc_list is listed but its policy is HAND-WRITTEN (asymmetric read/write): the
    # standard tenant_id = GUC form would hide global entries from every tenant, and a
    # nationally suppressed number would keep getting dialled. Migration a1c8e40f27b9
    # widened WITH CHECK by one branch so an UNTENANTED (ops) session can write a
    # `scope='global'` row; a tenant session still cannot, which is the property the
    # asymmetry exists for.
    "dnc_list",
    # One national-DND scrub of one campaign's list (SEC-COMP §3, migration
    # a1c8e40f27b9). Tenant data in the sense that matters: it is evidence about one
    # client's contact list, read by that client's launch gate and by every dispatch
    # tick. Carries counts and a provider reference and no phone number at all.
    "preference_scrub_runs",
    # The client's DLT Principal Entity registration + its WHYB Voice TM link. Tenant
    # data (their registrar ids), read by the campaign launch gate (SEC-COMP §3).
    "dlt_registrations",
    # Subscriber KYC for a telecom connection (R-11's last mitigation). Tenant data —
    # the business's own registry identifiers — read by the number-provisioning gate and
    # by the dispatch gate for self-serve tenants.
    "kyc_records",
    # One client-initiated verification run through a licensed aggregator (D-635,
    # migration b6e41d9c3a72). Tenant data: whose run it is, which branch, and how it
    # ended. The unauthenticated webhook reads it on an UNTENANTED session on purpose —
    # it has no tenant yet, that is what it is looking up — and everything downstream of
    # that lookup runs under `tenant_session`.
    "kyc_verification_requests",
    # The metadata of a client's uploaded KYC files (D-692, migration a7c3e91d5f20): the
    # business certificate and, on the manual path, the owner's ID. Tenant data; the bytes
    # are under `kyc-documents/{tenant}/` in object storage.
    "kyc_documents",
    # A client's acceptance of the no-cold-calls pledge (D-692). Tenant data, read by every
    # outbound gate. Append-only — see APPEND_ONLY_TABLES below.
    "outbound_pledge_acceptances",
    # A client's voice-platform workspace and its business-details application of the retired
    # engine (D-693, migration d93b6f2a4c18). Written by no code since D-1124 and kept until the
    # next release drops it (hard rule 8). Tenant data with one extra untenanted READ arm.
    "tenant_engine_workspaces",
    # One number-purchase request in a client's own workspace, keyed by its idempotency key
    # (D-693).
    "engine_number_purchases",
    # A client's way to its new number, and its documents at each account one is rented from
    # (D-1117, migration e7b2c9d4f1a6).
    "new_number_tasks",
    "number_applications",
    # A client business's own sub-account at the phone company (D-1126, migration
    # f3a8c1d6b742): its id there and its state, never its token.
    "carrier_accounts",
    # One of our cloned voices, cloned again into a client's own workspace (D-693).
    "engine_voice_clone_copies",
    # This tenant's own compliance application with the telephony carrier (the RESELLER
    # stage, migration c7a4f9e15b03). Tenant data — the business's own registration
    # paperwork and the carrier's decision on it — read by the number-acquisition gate
    # and by the dispatch gate for a number we supplied.
    "carrier_compliance_applications",
    # The retired first-campaign review (D-51, removed by D-783). Nothing reads or writes
    # it; it stays registered, with its RLS, until the release that drops it.
    "first_campaign_reviews",
    # One row per tenant per feature flag they are OFF the platform default for
    # (SURFACES §1, migration 3a91c7e04d58). Tenant data in the sense that matters here:
    # it is OUR configuration decision ABOUT one client, readable only through the admin
    # surface, and no other tenant may see it. Absence is the default, so most tenants
    # have no rows at all.
    "tenant_feature_flags",
    # The client's acceptance of the published legal documents (migration a9d4e70c31b8).
    # Tenant data: it names one client's owner and what they agreed to, and it is read by
    # that client's own readiness screen and by every outbound gate. Append-only — see
    # APPEND_ONLY_TABLES below.
    "legal_acceptances",
    "retention_policies",
    # Which tenants the nightly retention sweep must visit that the engine bridge cannot
    # name (D-368, migration b2e6f10c94d7). Its policy is HAND-WRITTEN like `dnc_list`'s
    # and asymmetric the other way: `tenant_isolation` is the strict own-tenant form for
    # every verb, and a second `FOR SELECT` policy lets an UNTENANTED session — the
    # retention worker, which has none — read across tenants. Both USING clauses consult
    # the GUC, so this is an ordinary tenant table and NOT an
    # `RLS_EXEMPT_TENANT_COLUMNS` entry; the alternative closures both needed one (on
    # `kb_sources` itself, which holds client content) and that is the price this shape
    # exists to avoid.
    "retention_worklist",
    "deletion_requests",
    # The client's rights desk (D-943, migration f2a9c4e7d613): its customers' DPDP
    # requests and the 90-day clock on each, named by `subject_ref` only. NOT append-only:
    # opened, then answered or refused once; each step is an `audit_log` row. DELETEd by
    # tenant erasure.
    "data_rights_requests",
    # The END of an engagement, executed and certified (migration f3a71c9e26b4): the
    # request that erases one client's caller data and is the only thing in this product
    # that writes `organizations.deleted_at`. Tenant data — it names one client and
    # carries the certificate they are handed — and RLS'd like every other row here.
    # NOT append-only: `completed_at` and `proof` are stamped on completion, exactly as
    # on `deletion_requests`.
    "tenant_erasure_requests",
    # A client's declaration of the numbers its automated calls come from (migration
    # e5c1a70b93f4, D-941). Tenant data: one client's calling numbers and its statement.
    "autodialer_notices",
    # WHYB Voice's filing of one client's authorised calling numbers with the telephone
    # company (migration c4e1a9b7d305, D-941 amended). Tenant data: that client's numbers.
    "a2p_number_filings",
    # One recording whose destruction an erasure OWES but could not lawfully perform yet
    # (migration 9c1d3e7a05f4). Tenant data: it names one of this client's calls and the
    # object key of its audio. NOT append-only — `erased_at` is stamped when the bytes
    # go, and the append-only artifact of an erasure is `deletion_requests.proof`.
    "recording_erasure_holds",
    # One erasure obligation at a SUB-PROCESSOR that no API of ours can discharge
    # (migration c9f4a2e17b83, D-433). Tenant data: it names one of this client's
    # erasures and the vendor-side ids an operator must quote to get the copy deleted.
    # NOT append-only, deliberately — the row's whole purpose is to move
    # `open -> requested -> confirmed|refused`, and an append-only version would need a
    # second table to answer the one question it exists to answer. The immutable trail
    # of the transitions is `audit_log`.
    "processor_erasure_tasks",
    "inbound_webhooks",
    "outbound_webhooks",
    # The pull feed (D-1049): one row per event at fan-out, deleted after 30 days and by
    # erasure; and one durable position per API key reading it.
    "integration_events",
    "integration_event_cursors",
    "kb_sources",
    "kb_documents",
    # The uploaded original behind a knowledge source version (D-534, migration
    # `b3f7c21ea940`): a client's PDF, spreadsheet, photograph or link. Tenant-scoped
    # and FORCE-RLS'd because every row either IS the client's content or dereferences
    # to it — `original_key` and `document_key` are object-storage keys pointing at the
    # document itself, which is `check_rls_coverage` rule 7(b)'s subject exactly.
    # Its policy is ASYMMETRIC in `retention_worklist`'s exact shape and for its exact
    # reason (migration f2b91c47e0a3): `tenant_isolation` is the strict own-tenant form
    # for every verb, and a second `FOR SELECT` policy lets the UNTENANTED session that
    # `workers/kb_ingest.sweep_kb_uploads` opens find rows stalled mid-ingest across the
    # fleet. `b3f7c21ea940` bought that read by widening the `FOR ALL` policy's WITH CHECK
    # too, which let an untenanted session UPDATE, DELETE and cross-tenant INSERT here —
    # measured, and closed. Both USING clauses consult the GUC, so this stays an ordinary
    # tenant table and NOT an `RLS_EXEMPT_TENANT_COLUMNS` entry.
    "kb_uploads",
    # The retrieval projection (D-502, migration `dc1aaeeeff02`): one row per published
    # chunk, holding a tsvector and an embedding and no content of its own. Tenant-scoped
    # and FORCE-RLS'd like every other derivative of a client's knowledge — and RLS is
    # load-bearing here rather than belt-and-braces, because a vector similarity query has
    # no natural key to get wrong: without the policy, forgetting the tenant predicate
    # returns a NEIGHBOUR'S nearest chunk and looks like a working search.
    "kb_chunks",
    # WHAT THE EXTERNAL SEARCH INDEX HOLDS (migration `b5e83f21c4d7`, TRD §6.3): one row per
    # chunk box 3 accepted, with the digest of what was sent.
    # It holds no content — but RLS is load-bearing here for a reason the projection above
    # does not have: this table is what decides which documents a DELETE sent to the vendor
    # is allowed to name, and the vendor's own build is single-tenant with one API key
    # (TRD §6.3), so a cross-tenant read here would become a cross-tenant erasure there.
    "kb_index_documents",
    # THE CALLER-DATA PROJECTION AND ITS SOURCE (D-503, migration c6b1f0d47e83).
    # `kb_chunks` one line up is the same shape over a client's own uploaded knowledge;
    # these two hold the same shape over a DATA PRINCIPAL's. Both get the FORCEd
    # `tenant_isolation` policy, and the leak they defend against is the one with no shape
    # to it: a `WHERE lead_id = ?` that leaks returns a row every screen shows as wrong,
    # while a vector query that leaks returns the NEAREST chunk in the fleet and reads as an
    # excellent search result.
    "caller_chunks",
    "caller_memories",
    # The call-back a caller asked for on a call (D-514, migration d8f31a7c2409). Tenant
    # data of the plainest kind — a phone number, a time we promised, and the gate's own
    # sentence for why we could not keep it — and FORCE-RLS'd like every other row that
    # names one of a client's callers. NOT append-only: the row IS a state machine
    # (`scheduled -> dialing -> one of five endings`), which is what lets one promise stay
    # one row however many times a tick claims it.
    "scheduled_callbacks",
    # WHO TAKES A CALL WHEN THE AGENT HANDS IT OVER, and every handover it fired (D-533,
    # migration c4a91e60d7b3). The members table is a client's own staff on their own
    # personal mobiles — the plainest PII this schema holds — and the attempts table names
    # the caller's conversation and the number that rang. Both FORCE-RLS'd. NEITHER is
    # append-only: the roster is edited by the client, and an attempt is a state machine
    # (`started -> connected | unreached | unknown | abandoned`) that lets one handover
    # stay one row from the mid-call notification to the post-call settlement.
    "agent_handoff_members",
    # THE CLIENT'S ONE BUSINESS PROFILE AND ITS ESCALATION ROSTER (D-695, migration
    # f4c8b2e6a1d9). Staff names, prices and staff mobiles; both FORCE-RLS'd. Not
    # append-only: the client edits both, and `audit_log` holds the trail.
    "business_profiles",
    "business_contacts",
    # Each client's AI-written examples and suggestions (D-827, migration e4b7c2d9a183).
    "business_copies",
    # A new owner's first run and its spoken brief (D-855, migration f8d2a6c4b1e7): the job,
    # the brief in the owner's words and the words heard from each recording. Not
    # append-only: each is a small state machine the worker moves.
    "first_runs",
    "first_run_recordings",
    # A paying client's agents moving into its own voice workspace, and its go-live guide
    # (D-859, migration b5d8f2a9c741). Not append-only: each move row is a small state
    # machine the worker moves, and the guide's marker is the owner's.
    "agent_workspace_moves",
    "go_live_guides",
    # A moved agent's developer-workspace copy kept for test calls on the shared trial line
    # while its client has no number (D-859, option A). Not append-only: retired with it.
    "agent_test_copies",
    # What the adoption job did with each agent's own engine agent (D-1019, migration
    # e4b9c2a7d6f3). Not append-only: a rerun updates the outcome.
    "agent_engine_retirements",
    "handoff_attempts",
    "kb_retrieval_logs",
    # The stored monthly QA report (SURFACES §2) and the weekly 5% spot-check queue
    # (SURFACES §1), migration d5b8a2c60e17. Both are tenant data: the report is the
    # client's own document and the sample names the client's own calls.
    "qa_reports",
    "qa_call_samples",
    # Knowledge gaps (D-Knowledge-Gaps): the per-(agent, topic) roll-up a client acts on
    # and the per-call occurrences behind its counts. Both are tenant data derived from a
    # client's own calls — the quotes are that client's callers' redacted words — and both
    # get the FORCEd tenant_isolation policy. NOT append-only: both hold derived data
    # (re-computable from the transcript), and the aggregate is a running tally the client
    # mutates; the immutable trail of dismiss/teach is `audit_log`.
    "knowledge_gaps",
    "knowledge_gap_occurrences",
    # Mistakes on real calls (D-949): a kind and a turn index per (call, kind) the turn
    # checks found. Tenant data derived from a client's own transcript, FORCE-RLS'd. NOT
    # append-only: a re-driven call replaces its own rows; the call's erasure CASCADEs.
    "call_mistakes",
    # The healer's automatic fixes of those mistakes in one agent's script (D-985): ids,
    # kinds, version numbers and times. FORCE-RLS'd; NOT append-only, a fix moves through
    # its states on one row and its steps are in `heal_actions`.
    "agent_mistake_fixes",
    # The healer's speech-habit blocks in one agent's call rules (D-1089): the agent's own
    # redacted words said on two or more calls, no lead's name. FORCE-RLS'd; NOT
    # append-only, a block moves watching -> fixed / rolled_back on one row.
    "agent_speech_heals",
    # What the in-app copilot remembers, per tenant AND per user (migration d4a9c17e6b02).
    # Tenant data of a shape nothing else here holds: prose a client's own STAFF typed about
    # their own console, plus the facts a background worker distilled out of it. Redacted on
    # write (`copilot/memory.redacted_content`), expired by the `copilot_memory` retention
    # category, and DELETEd whole by tenant erasure. NOT append-only: `distilled_at` is
    # stamped by the distillation worker, and these rows are meant to expire.
    "copilot_memories",
    # The copilot conversation ITSELF, per tenant AND per user (migration c7e0b2a94f13,
    # D-540) — the verbatim turns a person scrolls, as against the distillate one line up.
    # Redacted on write through the same `copilot/memory.redacted_content`; cleared when
    # the user's LAST session ends (`copilot/session_run.py`), expired by the `transcript`
    # retention category on the same clock as call transcripts, and DELETEd whole by
    # tenant erasure. NOT append-only: every one of those three is a deletion.
    "copilot_conversation_turns",
    # The files a person attached to Pip (migration f3c8a1d27e94, D-781): a name, a type, a
    # size and the key of an object in the private uploads bucket — never the bytes. Per
    # tenant AND per user; deleted with the conversation (session end, "start again"),
    # DELETEd whole by tenant erasure with the account's objects, and the bucket's 30-day
    # lifecycle rule is the backstop. NOT append-only.
    "copilot_uploads",
    # Tenant API keys (migration b1e7c4a9d2f3, D-1047): a digest of the secret, its scopes
    # and bindings. NOT append-only: `last_used_at` moves and a key is revoked in place.
    # The policy also admits a READ of the one row whose digest `app.api_key_sha256` names.
    "api_keys",
    # The API activity log (same migration, W2.8): route templates, statuses and problem
    # codes, never a path, query or body. NOT append-only: kept 30 days, then deleted.
    "api_requests",
    # An account owner turning Pip on (migration b4d7e2a9c815, D-788): who accepted which
    # disclosure version, when, over which text. Append-only — see APPEND_ONLY_TABLES.
    "copilot_consents",
    # The assistant's activity log and its background jobs (migration e6c2a9d41f07,
    # D-694). Tenant data: what the assistant did in this account, the redacted arguments
    # and the prior state it can restore, the Approvals inbox, and the progress of jobs it
    # ran here. NOT append-only: an action becomes `undone`, an approval is decided, a job
    # moves through its states — the immutable record of each act is `audit_log`. DELETEd
    # whole by tenant erasure.
    "copilot_actions",
    "copilot_jobs",
    # How each Pip answer went and its asker's thumbs (migration c9e4a7d2f15b, D-937):
    # tool names, action ids, timings, a gate refusal, a vote and a reason word, and for
    # `other` one short line redacted on write. Never the conversation text. NOT
    # append-only: the vote is changeable. Expired on the tenant's `copilot_memory` clock
    # and DELETEd whole by tenant erasure.
    "copilot_answer_outcomes",
    # The assistant's routines and their run history (migration d3a7f5c19e42). Tenant data:
    # a standing instruction one person wrote, redacted on write, and when it ran. The
    # routines table carries `kb_uploads`' asymmetric pair — the strict own-tenant
    # policy for every verb plus a `FOR SELECT` policy for the UNTENANTED routine tick —
    # so both USING clauses consult the GUC and it stays an ordinary tenant table. NOT
    # append-only: a routine is edited and its schedule advances. DELETEd by tenant erasure.
    "copilot_routines",
    "copilot_routine_runs",
    # Plans (D-893 F3, migration f4b8d2a61c39): one approved set action and its frozen
    # targets. `copilot_plans` carries the routines' asymmetric pair (a `FOR SELECT` for
    # the untenanted resume sweep). NOT append-only: a plan moves through its states and
    # each target records its outcome. DELETEd by tenant erasure.
    "copilot_plans",
    "copilot_plan_targets",
    # Charts kept on the account's home (D-934, migration c9d4e7a2b815): the chart's name
    # and arguments, never its figures. NOT append-only: renamed, reordered, removed.
    # DELETEd by tenant erasure.
    "dashboard_pins",
    # The auto-healer's tenant tables (D-701, migration b7d4e2a91c3f). A client's side of
    # an incident (`heal_client_incidents`, which also carries a `FOR SELECT` read for the
    # untenanted notice sweep), the owner-set fallback phone, the per-agent health windows
    # scored from real calls, and the behaviour changes waiting for a person. NOT
    # append-only: incidents resolve, proposals are decided, windows are re-scored.
    "heal_client_incidents",
    "heal_fallback_phones",
    "agent_health_windows",
    "heal_proposals",
    # The healer's voice fallback (D-987): per agent and voice when its calls last went
    # through and last failed, and each move to a backup voice. Ids, voice ids and times;
    # FORCE-RLS'd; NOT append-only, a switch moves through its states on one row.
    "agent_voice_history",
    "agent_voice_switches",
    # Which voice stands in for an agent's own after an engine switch (D-1097). Voice ids only;
    # FORCE-RLS'd; NOT append-only, a pair used again moves its `updated_at`.
    "agent_voice_moves",
    # What a campaign works from (D-992): its documents, links and notes, including notes
    # learned from its own calls. FORCE-RLS'd; archived, never deleted. Retired by
    # `campaign_sources`, the sources a campaign picks from What your agents know (ids only).
    "campaign_materials",
    "campaign_sources",
    # The company training every agent of a client is given (founder, 16 Nov 2026), and its
    # retired materials table (D-996), kept until a later release drops it. FORCE-RLS'd.
    "company_trainings",
    # Inbound lines (D-997): what a number says, in one agent's voice, and the knowledge
    # sources each was written from. FORCE-RLS'd; lines archived, never deleted.
    "inbound_lines",
    "inbound_line_sources",
    # Every saved version of a campaign's or line's script (D-1039). FORCE-RLS'd.
    "script_versions",
    # Pip's paragraph about each IST week of an account, from counts only. FORCE-RLS'd.
    "weekly_summaries",
    "company_training_materials",
    # A client's existing number forwarded to its WHYB Voice number (D-746, migration
    # d6f2b8a41c73): the line and its findings, each verification-call run (CAS-updated;
    # `audit_log` is the immutable record), and the once-per-caller "save our number"
    # message, keyed on a keyed hash of the caller's number.
    "forwarded_lines",
    "forwarding_tests",
    "save_number_messages",
    # A client's own WhatsApp Business Account connected through Meta's Embedded Signup and
    # the message templates submitted to it (D-784, migration c8e5a2f7d914). The account's
    # read policy also admits the one row a verified Meta webhook names
    # (`db/session.whatsapp_waba_session`); writes are own-tenant only.
    "whatsapp_accounts",
    "whatsapp_templates",
    # D-869 (migration b9e4d2a7c513): which announcements an account has put away, and how
    # far each person has read the bell's feed. Neither holds a caller's data; both are an
    # account's own state and FORCE-RLS'd like every other one.
    "announcement_dismissals",
    "notification_reads",
    # D-1048 (migration c7d3a9e5f218): each person's alert table, quiet hours and daily cap;
    # and what the alert gate decided for each owner alert (sent, held, folded, released) plus
    # the bell items a job posts. Our own sentences and ids only, never a caller's details.
    "notification_preferences",
    "notification_deliveries",
    # D-1054 (migration f3a8c6e2d417): each person's phones and browsers for phone alerts, the
    # Web Push endpoint and keys. No caller's data; deleted when the person leaves the account.
    "push_subscriptions",
    # Pip's notes (D-936, migration e5b9d3f7a248): what the hourly detectors noticed in an
    # account, one row per episode, ids and counts only. NOT append-only: a note is seen,
    # dismissed, acted on and resolved. DELETEd by tenant erasure; notes older than
    # `copilot/notes.KEEP_DAYS` are pruned by the detector run.
    "copilot_notes",
    # A client's "Need more? Ask us." for more calls at once (migration e3b8d1f6a924):
    # who asked, how many, an optional note, and the operator's answer.
    "call_line_requests",
]

# Tables deliberately OUTSIDE tenant isolation, with reasons — the RLS coverage
# guardrail requires every exception to be listed here.
#
# Two shapes live in one dict, and the name is now narrower than the contents:
# `audit_log` and `engine_agent_routes` CARRY a tenant_id and are not policied on it,
# while the `platform_*` tables carry no tenant_id at all because they are platform
# state. They share the only property that matters to a reviewer — "this table is
# deliberately not tenant-isolated, and here is why" — so they share one list rather
# than growing a second one nobody would think to read. `check_rls_coverage` judges
# both: an entry must still name a table this repo actually has, whichever shape it is.
#
# This dict is the cheapest way to smuggle a tenant table past hard rule 1, so it is
# fenced on three sides: `check_rls_coverage` rejects an entry whose table no longer
# exists (a stale exemption hides the next real gap) and one whose reason is too thin
# to review, and `tests/guardrail_audit_test.py` pins the exact key set — adding an
# exemption costs a visible diff in a test, not one line here.
RLS_EXEMPT_TENANT_COLUMNS = {
    "audit_log": (
        "the hash chain is GLOBAL: every insert reads the previous entry_hash with "
        "`ORDER BY at DESC LIMIT 1` across all tenants (compliance/audit.py), so a "
        "tenant policy would silently fork the chain per tenant and make the whole "
        "ledger unverifiable. Admin-realm surfaces also read it cross-tenant, and "
        "every such read is itself audited."
    ),
    "engine_agent_routes": (
        "inbound routing table, and THE EXEMPTION IS FOR READS AND ONLY READS. An engine "
        "webhook arrives with only the VENDOR agent id and no session, so resolving it "
        "to a tenant is inherently cross-tenant, and `engine_agent_routes_global_read` "
        "(FOR SELECT USING (<guc> IS NULL)) is what keeps that working. THAT ARM IS THE "
        "UNTENANTED SESSION AND ONLY IT since migration d7c2f4a91b83: it was "
        "`USING (true)`, which — permissive policies being OR'd per command — let a "
        "session scoped to tenant A READ tenant B's routes (measured as `whyb_app`, "
        "14 Sep 2026: `count = 1` on a neighbour's row). Nothing in this entry ever "
        "argued for that; every question it names is one no tenant session can ask. "
        "EVERY WRITE VERB IS "
        "POLICIED AGAINST THE ROW'S OWN TENANT: since migration b8e2d47f0c19 the FORCEd "
        "`tenant_isolation` policy is the strict repo-wide form `tenant_id = <guc>` for "
        "USING and WITH CHECK alike, so a session with NO `app.tenant_id` — ops, a "
        "worker, a sweep — can read every row here and write none of them. IT USED TO "
        "CARRY `OR <guc> IS NULL` ON BOTH, which handed every untenanted writer, present "
        "and future, INSERT/UPDATE/DELETE over any tenant's row (measured as "
        "`whyb_app`: an untenanted INSERT naming an arbitrary tenant returned "
        "`INSERT 0 1`), on the table that decides WHICH AGENT AN INBOUND NUMBER REACHES. "
        "c4b70e928a1f wrote that arm down as deliberate because the drift sweeps used "
        "it; what closed it is that they never needed it. The sweeps' cross-tenant leg "
        "is the BATCH READ (`claim_drift_batch`/`claim_kb_drift_batch`), which the "
        "global-read policy buys and which is still untenanted, and every candidate it "
        "returns already names its tenant — so `record_drift`/`record_kb_drift` stamp "
        "`drift_state`/`kb_drift_state` under `tenant_session(candidate.tenant_id)`, the "
        "same per-tenant re-scoping `dispatch_scan` (a8d4f21c9b06) chose over a "
        "privileged role. Before c4b70e928a1f a session scoped to tenant A could also "
        "DELETE, deactivate or RE-TENANT tenant B's inbound route — the same bug "
        "e4f2a86b13d7 fixed on `dnc_list`, where a widened read had quietly widened the "
        "writes. The table stays listed here rather than in TENANT_TABLES because its "
        "read genuinely is global and cannot satisfy the GUC rule; `rls_sweep_test` "
        "carries the behavioural pin for the write half. "
        "Keeping "
        "this two-id lookup in its own global table is what lets `agents` stay FORCE-RLS'd "
        "(hard rule 1) instead of needing an exemption. Carries no PII and no call data. "
        "It is also the row that STANDS FOR one vendor-side agent object, which is why "
        "the drift sweep's record lives here (`drift_state`, `drift_checked_at`, "
        "`drift_detected_at`; migration d4b8e1c73f05): a global work queue ordered by "
        "staleness and a cross-tenant ops summary are both unaskable from a tenant "
        "session, and the alternative was an exemption on `agents` itself. Those three "
        "columns hold a verdict from a fixed five-value vocabulary and two timestamps — "
        "no prompt, no disclosure line, no detail sentence, which is why the operator-"
        "readable sentence stays on the tenant-scoped per-agent endpoint. The KNOWLEDGE "
        "sweep's record lives here for identical reasons (`kb_drift_state`, "
        "`kb_drift_checked_at`, `kb_drift_detected_at`; migration a7c31e05b8d4): its unit "
        "of observation is one `list_kb(agent_ref)` round trip — an AGENT, not a source — "
        "and the engine-side copy no row of ours names has no `kb_sources` row to be "
        "written on at all, while `kb_sources` is FORCE-RLS'd and so can answer neither "
        "the global staleness queue nor the cross-tenant ops summary. Those three hold a "
        "verdict from a fixed six-value vocabulary and two timestamps: no source name, no "
        "chunk, and no engine handle. Since migration f3a8c61d2e57 (D-678) the row also "
        "carries the vendor agent's WEBHOOK ENDPOINT: an id, a check timestamp, a rate key "
        "from a fixed vocabulary, and the endpoint's signing secret as an AES-GCM ENVELOPE "
        "under the engine intake key — never plaintext. The voice-runtime receiver must "
        "find that secret with no tenant in hand to verify a signed delivery, which is "
        "exactly the read this exemption already grants."
    ),
    "engine_kb_routes": (
        "No longer written (D-1124). The claim that tied ONE vendor knowledge base to one "
        "tenant (migration "
        "f1c9e0a73b46, D-519), and the exemption is for READS ONLY on exactly "
        "`engine_agent_routes`'s pattern — `engine_kb_routes_global_read` "
        "(FOR SELECT USING (<guc> IS NULL), narrowed from `USING (true)` by migration "
        "d7c2f4a91b83 — the wider form let a tenant session read a neighbour's claim, "
        "which no sentence here asks for) beside a FORCEd `tenant_isolation` policy "
        "covering INSERT/UPDATE/DELETE, so one client's session can neither read, delete "
        "nor re-tenant another's claim. THAT WRITE POLICY IS `tenant_id = <guc>` AND NOTHING ELSE "
        "since migration b8e2d47f0c19: it carried `OR <guc> IS NULL` too, which let any "
        "untenanted session insert, re-tenant or delete any claim here (measured), and "
        "unlike `engine_agent_routes` this table never had an untenanted writer to lose "
        "— every write is `kb/service.record_engine_kb_ref`, reached only from "
        "`publish_source`, whose two callers (`admin/routes.publish_kb`, "
        "`workers/kb_ingest`) both open `tenant_session` first. The read genuinely is "
        "global: we run ONE engine account for "
        "every tenant, the vendor's knowledge base is an ACCOUNT-level object with no "
        "owner field, and the question the orphan sweep asks — which objects on this "
        "account does no tenant of ours claim — cannot be asked from a tenant session at "
        "all. Keeping it here is what lets `kb_sources` and `kb_documents`, which hold "
        "the client's actual content, stay FORCE-RLS'd with no exemption. Carries four "
        "opaque ids, a content digest and two timestamps: no source name, no chunk, no "
        "PII. NOT append-only — the handle is recorded on attach and the row is deleted "
        "on detach, which is the same lifecycle the JSONB key it replaces had."
    ),
    "pipecat_kb_objects": (
        "No longer written (D-763). The former owned runtime's knowledge objects "
        "(D-592, migration `e2f5a91c8d47`), and THE EXEMPTION IS FOR READS ONLY on "
        "`engine_kb_routes`' exact pattern — `pipecat_kb_objects_global_read` "
        "(FOR SELECT USING (<guc> IS NULL), narrowed from `USING (true)` by migration "
        "d7c2f4a91b83 for `engine_kb_routes`' reason) beside a FORCEd `tenant_isolation` "
        "policy covering INSERT/UPDATE/DELETE, so one client's session can neither read, "
        "delete nor re-tenant another's object. The UNTENANTED read genuinely is needed, "
        "for the identical reason: "
        "`VoiceEngine.list_account_kb` asks which objects on this account no tenant of "
        "ours claims — the question `list_kb` structurally cannot answer, because it reads "
        "the AGENT — and it cannot be asked from a tenant session at all. An account "
        "listing that answered EMPTY under RLS would be a positive claim that the account "
        "is clean, which is the one answer that method may never give by accident. "
        "Keeping the objects here is what lets `kb_sources` and `kb_documents`, which hold "
        "the client's actual content, stay FORCE-RLS'd with no exemption. Carries a "
        "handle, a tenant id, an agent ref, our own source id, a four-value state word and "
        "a timestamp: no source name, no chunk, no prompt, no PII. NOT append-only — the "
        "object is recorded on attach and the row is deleted on detach, the same lifecycle "
        "`engine_kb_routes` has."
    ),
    "fx_rate_observations": (
        "platform-scoped. The published USD/INR rate this deployment pulls every five "
        "minutes (migration b6f21d9c4e07). There is ONE exchange rate for the whole "
        "platform at an instant — no tenant whose row this could be — so it carries no "
        "tenant_id rather than a decorative one that would make it LOOK tenant-scoped to "
        "every column-driven sweep. No client-realm route names it: the conversion reads "
        "the rate from memory (`core/fx.py`) and the console reads the history behind "
        "`platform:config` in the admin realm. Holds a currency pair, a NUMERIC rate, two "
        "dates and a source URL — no PII, no credential, no tenant data. Append-only (see "
        "APPEND_ONLY_TABLES): it is the evidence behind `usage_events.meta.fx_rate`."
    ),
    "platform_settings": (
        "platform-scoped, admin realm only (PLATFORM-CONFIG §5). One engine selection, "
        "one calling window, for every client at the same instant — there is no tenant "
        "whose row this could be, so it carries no tenant_id rather than a decorative "
        "one that would make it LOOK tenant-scoped to every column-driven sweep. "
        "Reachable only behind `platform:config` in the admin realm; every write is "
        "step-up confirmed and lands an audit_log row in the same transaction. Holds no "
        "PII and no credential — a key whose NAME marks it as a credential is refused "
        "at the boundary and lives encrypted in platform_secrets instead."
    ),
    "platform_secrets": (
        "platform-scoped, admin realm only (PLATFORM-CONFIG §5). Vendor credentials for "
        "the whole deployment — one Bolna key, one Sarvam key — so there is no tenant "
        "whose row this could be and it carries no tenant_id. Reachable only behind "
        "`platform:secrets` in the admin realm, and NO route returns plaintext on any "
        "surface: a session gives write access, never read access. What stops PII "
        "leaking is that nothing here is PII and nothing here is readable — the only "
        "plaintext fragment on disk is `last_four`. Per-TENANT credentials are a "
        "different table (§11) and that one carries tenant_id + FORCEd RLS."
    ),
    "platform_config_version": (
        "platform-scoped, admin realm only (PLATFORM-CONFIG §6). One integer that every "
        "process polls to learn whether the config changed; it is bumped by a trigger on "
        "platform_settings rather than by any application write. No tenant_id, because "
        "the fact it carries is 'the platform's configuration moved' — there is no "
        "per-tenant version of that. Holds no PII, no credential and no tenant data."
    ),
    "platform_state": (
        "platform-scoped, admin realm only. The big red switch and the telemarketer "
        "registration: one halt for every client at the same instant, and one TM "
        "registration for WHYB Voice as an entity — the same shape as platform_settings "
        "above and listed for the same reason. No tenant_id, because there is no tenant "
        "whose row this could be; a decorative one would make it LOOK tenant-scoped to "
        "every column-driven sweep and invite a policy that would let one client's "
        "session see, or worse clear, the global halt. Holds no PII."
    ),
    "platform_maintenance_windows": (
        "platform-scoped, admin realm only (D-544). One planned outage for every client "
        "at the same instant — the same shape and the same argument as platform_state "
        "above, and it drives that row: activating a window is what writes "
        "load_shed_mode = 'maintenance'. There is no tenant whose row this could be, and "
        "a decorative tenant_id would invite a policy letting one client's session read "
        "or CLEAR the platform's own outage state. Holds an operator's sentence, five "
        "timestamps, a state word and a straggler COUNT: no tenant id, no call, no "
        "number, no name. Clients read it only through the two surfaces that project it "
        "for them — the banner route and the 503 problem body — never the row."
    ),
    "platform_announcements": (
        "platform-scoped, admin realm only (D-869). The announcement bar an operator "
        "composes for every client, trial clients, paid clients or one named client: one "
        "message that is the platform's, not any tenant's, so there is no tenant whose row "
        "it could be. `target_tenant_id` names the ONE-client audience and is a target, "
        "never an owner — a policy on it would hide the row from the operator who wrote "
        "it. Holds an operator's sentence, an optional link, a tone and four instants: no "
        "call, no number, no caller. Clients read it only through "
        "`announcements/service.active_for`, which applies the audience, never the row."
    ),
    "platform_engine_health": (
        "platform-scoped. One row per (engine, minute) counting the voice engine's "
        "server-side failures, which is the state behind the `engine_error_spike` alarm "
        "(OPERATIONS §4). The vendor is either answering or it is not — that is one fact "
        "for the whole platform and there is no tenant whose row it could be. Holds an "
        "engine name, a minute and two integers: no tenant id, no call, no number."
    ),
    "platform_engine_state": (
        "platform-scoped. One row per engine: its current run of consecutive failures, "
        "behind the operator engine-health panel and the retry ladders. The "
        "engine is answering or it is not, for everybody at once, so there is no tenant "
        "whose row it could be. Holds an engine name, a count, four instants, a route "
        "template and an error class: no tenant id, no call, no number."
    ),
    "platform_dashboard_data_use": (
        "platform-scoped, admin realm only (PLATFORM-CONFIG §5). What an operator attested "
        "about ONE LLM provider's data-use terms for the dashboard assist leg — one vendor "
        "account per provider for the whole deployment, so there is no tenant whose row this "
        "could be and it carries no tenant_id. Reachable only behind `platform:config`."
    ),
    "platform_in_call_data_use": (
        "platform-scoped, admin realm only (PLATFORM-CONFIG §5). What an operator attested "
        "about ONE LLM provider's data-use terms for raw caller speech on our own model "
        "(D-839) — one vendor account per provider for the whole deployment, so there is no "
        "tenant whose row this could be and it carries no tenant_id. Reachable only behind "
        "`platform:config`."
    ),
    "platform_model_prices": (
        "platform-scoped, admin realm only (PLATFORM-CONFIG §5). Operator-attested vendor "
        "list prices per LLM model, effective-dated — one Azure/OpenAI/Google subscription "
        "for the whole deployment, one price per model at an instant, so there is no tenant "
        "whose row this could be and it carries no tenant_id. Reachable only behind "
        "`platform:config` in the admin realm; every attestation is step-up confirmed and "
        "lands an audit_log row in the same transaction. Holds a model identifier, two "
        "NUMERIC USD-per-Mtok figures, an attester id and a source note — no PII, no "
        "credential, no tenant data. Append-only (see APPEND_ONLY_TABLES): a correction is "
        "a new effective-dated row, never an edit, so a re-rendered invoice resolves the "
        "price that was live in the month it is re-rendering."
    ),
    "platform_voice_catalog": (
        "platform-scoped (D-585). The voice catalogue READ FROM THE ENGINE ACCOUNT and "
        "cached — which TTS voices our engine account will actually accept, including "
        "voices the founder has cloned on it. One account serves every tenant and its "
        "voice list is the same list for all of them, so there is no tenant whose row any "
        "of these could be and it carries no tenant_id. Written by the voice-catalogue sync "
        "(`agents/voice_sync.py`, an ARQ cron plus an ops refresh) and by the operator "
        "CURATION write (`agents/hosted_voices.set_hosted_curation`, behind "
        "`PATCH /v1/ops/voices/hosted` on `ops:manage`, audited in the same transaction). "
        "Read through `agents/hosted_voices.offered_hosted_voices`, which answers the "
        "same catalogue to every tenant. Mostly a cache, NOT a ledger: refreshed whole and "
        "not in APPEND_ONLY_TABLES. "
        "⚠ ONE COLUMN IS NOT RE-DERIVABLE and that changes what a DELETE here means: "
        "`curation_state` is an operator's decision about what this platform sells, not a "
        "copy of the vendor's list, which is why a voice the vendor stops listing is "
        "stamped `withdrawn_at` rather than deleted — a delete would silently un-curate a "
        "voice that came back. Nothing here is still PII, a credential or tenant data."
    ),
    "platform_voice_comparison_rounds": (
        "platform-scoped, admin realm only (D-946). An operator's blind listening round "
        "between voices of OUR OWN Cartesia and Sarvam provider accounts: the voices, the test "
        "sentences an operator typed, and two character counters. No client's agent, call, "
        "caller or voice is in it, so there is "
        "no tenant whose row this could be and it carries no tenant_id. Reachable only "
        "behind `ops:manage` (`ops/voice_comparison_routes.py`); every write is audited."
    ),
    "platform_voice_comparison_trials": (
        "platform-scoped, admin realm only (D-946). One pair of a "
        "`platform_voice_comparison_rounds` round and the operator's two naturalness "
        "scores and preference for it: integers, a letter, an admin id and a timestamp. No "
        "tenant data, PII or credential, so no tenant_id. Reachable only behind "
        "`ops:manage`; every rating is audited."
    ),
    "platform_mistake_fixes": (
        "platform-scoped, admin realm only (D-949). An operator's note of what was changed "
        "for one mistake kind of the platform's own speaking rules: a kind name, a note, an "
        "admin id and a time. The kinds are the platform's rules, the same for every client, "
        "so there is no tenant whose row this could be and it carries no tenant_id. Written "
        "only behind `ops:manage` (`agents/call_mistake_routes.py`), every row audited."
    ),
    "platform_tts_prices": (
        "platform-scoped, admin realm only (D-547, plan §3.5). The operator-attested TTS "
        "price per VOICE PROVIDER, effective-dated — one Cartesia account and one Sarvam "
        "account for the whole deployment, one price per provider at an instant, so there "
        "is no tenant whose row this could be and it carries no tenant_id. It exists "
        "because a BYOK synthesizer leg costs nothing from the engine and is billed by the "
        "vendor as a monthly plan, so the only figure that can reach `unit_cost_paid` is "
        "one a human read off an invoice (hard rule 7). `ops/model_pricing.attest_tts_price` "
        "is the only writer and it REQUIRES its caller to be step-up confirmed and to write "
        "the audit row on the same session — the same contract `attest_price` carries. The "
        "ops route that calls it is `POST /v1/ops/tts-prices/{provider}` "
        "(`ops/model_price_routes.tts_router`), on the model-pricing panel because it is the "
        "same act. Holds a provider name, one "
        "NUMERIC rupees-per-1k-characters figure, an attester id and a source note — no "
        "PII, no credential, no tenant data. Append-only (see APPEND_ONLY_TABLES): a "
        "correction is a new effective-dated row, never an edit, so a re-rendered month "
        "resolves the price its minutes were metered at."
    ),
    "platform_inr_llm_prices": (
        "platform-scoped, admin realm only. The operator-attested RUPEE price per million "
        "tokens of a platform LLM billed in INR (Sarvam `sarvam-105b`: the dashboard "
        "assistant's standby and the first post-call extraction pass), effective-dated — one "
        "Sarvam account for the whole deployment, so there is no tenant whose row this could "
        "be and it carries no tenant_id. The only figure that may reach `unit_cost_paid` for "
        "that leg (hard rule 7). `ops/model_pricing.attest_inr_llm_price` is the only writer "
        "and requires a step-up-confirmed caller writing the audit row on the same session; "
        "the route is `POST /v1/ops/inr-llm-prices/{model}`. Holds a model id, three NUMERIC "
        "figures, an attester id and a source note — no PII, no credential, no tenant data. "
        "Append-only (see APPEND_ONLY_TABLES)."
    ),
    "platform_engine_minute_prices": (
        "platform-scoped, admin realm only (D-678). The operator-attested rupees per billed "
        "minute an ENGINE costs us, per rate key, effective-dated — one account per engine "
        "for the whole deployment, so there is no tenant whose row this could be and it "
        "carries no tenant_id. It exists because no engine states one per-call cost we may "
        "meter, so the only figure that may reach `unit_cost_paid` for its minutes is one a "
        "human read "
        "off an invoice (hard rule 7). `billing/engine_minutes.attest_engine_minute_price` "
        "is the only writer and requires a step-up-confirmed caller writing the audit row on "
        "the same session. Holds an engine name, a rate key, one NUMERIC figure, an attester "
        "id and a source note — no PII, no credential, no tenant data. Append-only (see "
        "APPEND_ONLY_TABLES)."
    ),
    "platform_cost_attestations": (
        "platform-scoped, admin realm only (D-840). The operator-attested cost inputs that are "
        "not a per-minute engine price — the payment gateway's fee on a client's top-up and "
        "the monthly rent of a number rented at an engine or its carrier — effective-dated, "
        "for one account each, so it carries no tenant_id. "
        "`billing/cost_attestations.attest_cost` is the only writer "
        "and requires a step-up-confirmed caller writing the audit row on the same session. "
        "Holds a subject word, one NUMERIC figure, an attester id and a source note — no PII, no "
        "credential, no tenant data. Append-only (see APPEND_ONLY_TABLES)."
    ),
    "platform_engine_model_bands": (
        "platform-scoped, admin realm only. The per-minute band (`none` or `premium`) an "
        "operator recorded for one of the retired engine's own models — one account for the "
        "whole deployment, so there is no tenant whose row this could be and it carries no "
        "tenant_id. Written by no route since D-1124 and kept until the next release drops "
        "it (hard rule 8). Holds an engine name, a "
        "model id, a band word, a recorder id and a source note — no PII, no credential, no "
        "tenant data. Append-only (see APPEND_ONLY_TABLES)."
    ),
    "platform_tts_plan_fees": (
        "platform-scoped, admin realm only (D-547, Phase D.3). What a voice vendor BILLED US "
        "for one IST month, attested by an operator off the invoice — one Cartesia account "
        "for the whole deployment, one fee per month, so there is no tenant whose row this "
        "could be and it carries no tenant_id. It is the twin of `platform_tts_prices` one "
        "question along: that table says what one CHARACTER costs (the figure a usage row "
        "multiplies), this one says what the whole MONTH cost, and their difference is the "
        "allotment nobody spoke into — the only figure that says whether the plan is the "
        "right size. ⚠ IT IS NOT AN INPUT TO `unit_cost_paid` and must never become one: "
        "dividing a fee by a month's characters after the fact would re-price a month whose "
        "ledger rows are already written. `ops/model_pricing.attest_tts_plan_fee` is the "
        "only writer and REQUIRES its caller to be step-up confirmed and to write the audit "
        "row on the same session; the route is `POST /v1/ops/tts-prices/{provider}/plan-fee` "
        "and the read surface is `GET /v1/admin/spend`'s `tts_plan`. Holds a provider name, "
        "a YYYY-MM string, one NUMERIC rupee figure, an attester id and a source note — no "
        "PII, no credential, no tenant data. Append-only (see APPEND_ONLY_TABLES): a "
        "correction is a new dated row for the SAME month, never an edit, so the record of "
        "what we believed we were billed survives the correction that superseded it."
    ),
    "platform_ai_usage": (
        "platform-scoped, admin realm only (D-499). The ADMIN copilot's AI spend — an "
        "operator asking the assistant about platform state, or asking it while viewing a "
        "client. The payer is WHYB Voice, never the client, so there is no tenant whose row "
        "this could be and it carries no tenant_id. `viewing_tenant_id` is CONTEXT and not "
        "a payer: nothing prices it, it is nullable, and it is SET NULL on tenant delete. "
        "Holds unit types, NUMERIC token quantities and INR unit costs, an operator id, a "
        "model name and a feature name — no prompt, no answer, no PII. Append-only (see "
        "APPEND_ONLY_TABLES): it is the ledger `platform_ai_spend` counts, so hard rule 4 "
        "binds it exactly as it binds usage_events."
    ),
    "admin_copilot_memories": (
        "platform-scoped, admin realm only (D-499). What the ADMIN copilot remembers for "
        "one OPERATOR — the admin-realm twin of `copilot_memories`, which is tenant-scoped "
        "and whose `user_id` is a foreign key to `users`. An operator is a row in "
        "`admin_users` and the memory is about platform state, so there is no tenant whose "
        "row this could be. `viewing_tenant_id` records which account was on screen when "
        "the memory formed so a fact learned on one client's page is not recalled as a "
        "fact about the platform; it is nullable and SET NULL on tenant delete. Content is "
        "redacted on the way in by the same `copilot/memory.redacted_content` the client "
        "table uses, and CASCADEs away with the operator's account. Deleted after 180 days by "
        "`workers/copilot_quality`, and with the account it was made while looking at."
    ),
    "admin_copilot_conversation_turns": (
        "platform-scoped, admin realm only (D-540). The ADMIN copilot's CONVERSATION for "
        "one OPERATOR — the admin-realm twin of `copilot_conversation_turns`, which is "
        "tenant-scoped and whose `user_id` is a foreign key to `users`. An operator is a "
        "row in `admin_users` and the conversation is about platform state, so there is no "
        "tenant whose row this could be. `viewing_tenant_id` records which account was on "
        "screen so a conversation held on one client's page is not re-read as a "
        "conversation about the platform; it is nullable and SET NULL on tenant delete. "
        "Content is redacted on the way in by the same `copilot/memory.redacted_content` "
        "the client table uses, it CASCADEs away with the operator's account, and it is "
        "cleared when that operator's last session ends — which on this realm is an "
        "8-hour absolute bound, shorter than any retention period we publish."
    ),
    "admin_copilot_uploads": (
        "platform-scoped, admin realm only (D-781). The files an OPERATOR attached to the "
        "admin console assistant — a name, a type, a size and an object key in the private "
        "uploads bucket, never the bytes — the admin-realm twin of `copilot_uploads`, whose "
        "`user_id` is a foreign key to `users`. `viewing_tenant_id` is context, SET NULL on "
        "tenant delete. Deleted when that operator's last session ends, CASCADEs away with "
        "the operator's account, and the bucket's 30-day lifecycle rule is the backstop."
    ),
    "admin_dashboard_pins": (
        "platform-scoped, admin realm only (D-934). The charts operators keep on the admin "
        "home, shared by every operator: a chart name from `copilot/charts.ABILITIES`, its "
        "arguments (a window in days), a title and a position. Each card re-runs on the "
        "directory session under the viewing operator's own permissions, so the row holds "
        "no figure, no tenant data and no PII. `created_by` is an `admin_users.id`, SET "
        "NULL when the operator leaves. NOT append-only: renamed, reordered and removed."
    ),
    "admin_copilot_actions": (
        "platform-scoped, admin realm only (D-694). The ADMIN assistant's activity log for "
        "one OPERATOR — the admin-realm twin of `copilot_actions`, which is tenant-scoped "
        "and whose actor is a `users.id`. An operator is a row in `admin_users` and the "
        "actions it logs change PLATFORM state (the outbound halt), so there is no tenant "
        "whose row this could be. `viewing_tenant_id` records which account was on screen "
        "as context; it is nullable and SET NULL on tenant delete. Arguments are redacted "
        "on the way in, and every act it records also has its own audit_log row. Deleted "
        "after 180 days by `workers/copilot_quality`; the erasure of the account on screen "
        "empties it."
    ),
    "admin_copilot_answer_outcomes": (
        "platform-scoped, admin realm only (D-937). How each ADMIN assistant answer went for "
        "one OPERATOR and that operator's thumbs — the admin-realm twin of "
        "`copilot_answer_outcomes`, which is tenant-scoped and whose asker is a `users.id`. An "
        "operator is a row in `admin_users`, so there is no tenant whose row this could be. "
        "`viewing_tenant_id` is context, nullable and SET NULL on tenant delete. Holds tool "
        "names, action ids, timings, a vote and a reason word; the optional note is redacted "
        "on write. Never the conversation text. Pruned after 90 days by "
        "`workers/copilot_quality.alarm_copilot_quality`."
    ),
    "platform_list_rates": (
        "platform-scoped, admin realm only (PLATFORM-CONFIG §5). The self-serve list price "
        "per calling minute, effective-dated (D-492) — ONE published price for the whole "
        "self-serve motion at an instant, and a MANAGED client's price is their `plans` row "
        "rather than this, so there is no tenant whose row this could be and it carries no "
        "tenant_id. Written only from the ops config route, in the same transaction as the "
        "`platform_settings` change it dates; every such write is step-up confirmed and "
        "lands an audit_log row. Holds a rate key, an instant, one NUMERIC INR figure, the "
        "operator's id and their stated reason — no PII, no credential, no tenant data. "
        "Append-only (see APPEND_ONLY_TABLES): a price correction is a new effective-dated "
        "row, never an edit, so a closed month's statement resolves the rate it was struck "
        "at instead of being re-priced by every later rate move."
    ),
    "platform_list_rate_cancellations": (
        "platform-scoped, admin realm only (D-550). ONE row per credit-pack card an "
        "operator scheduled and then withdrew before it took effect — the instant that was "
        "withdrawn, who withdrew it and why. It is the compensating entry hard rule 4 "
        "requires: `platform_list_rates` is append-only and cannot be edited, so a card is "
        "un-scheduled by recording that it was, never by deleting the rates. A card is one "
        "published price for the whole self-serve motion at an instant (a MANAGED client's "
        "price is their `plans` row), so there is no tenant whose row this could be and it "
        "carries no tenant_id. Written only from the ops rate-card route, step-up "
        "confirmed, with an audit_log row in the same transaction. No PII, no credential, "
        "no tenant data. Append-only itself (see APPEND_ONLY_TABLES): a withdrawal that "
        "could be un-recorded would spring the cancelled card back into force on every "
        "reader at once."
    ),
    "platform_ai_spend": (
        "platform-scoped, admin realm only. The dashboard AI's monthly spend against the "
        "platform ceiling (D-127) — OUR bill to Google, not a client's, so there is no "
        "tenant whose row it could be. Its own migration (e1a7c93d5b02) already asserted "
        "the equivalence with platform_settings that this registry did not honour until "
        "now. Holds a month key and NUMERIC totals: no prompt, no answer text, no PII."
    ),
    "platform_speaking_rate": (
        "platform-scoped, admin realm only. How many CHARACTERS the fleet's agents spoke "
        "per minute of call (D-557) — three totals a month, from every tenant's calls, "
        "because a speaking rate is the property of a FLEET and no single tenant's figure "
        "can price a cost floor. It is `platform_ai_spend`'s shape and `platform_tts_volume`'s "
        "reason: the cross-tenant sum it holds is unaskable in app code (`calls` and "
        "`transcript_turns` FORCE RLS and an untenanted read of either returns zero rows and "
        "reports SUCCESS), and reaching for the admin DB role to get one would break hard "
        "rule 1. WHAT KEEPS IT FROM BEING A LEAK: it holds a month key, a call COUNT, a "
        "character COUNT and a seconds total — three integers and no text. Its source is "
        "`transcript_turns`, and what crosses is a `length()`, never a character of a "
        "transcript, so hard rules 5 and 6 are not engaged; there is no call id, no tenant id "
        "and no phone number in it, and none can be recovered from a sum. NOT append-only "
        "(see APPEND_ONLY_TABLES) because it is a counter and not a ledger — every figure is "
        "re-derivable from the calls and turns that produced it, which is how migration "
        "a3f81c2e6d94 backfills it."
    ),
    "platform_tts_volume": (
        "platform-scoped, admin realm only. How many Studio (Cartesia) call-minutes and "
        "characters the WHOLE fleet spoke in one IST month (D-556) — the volume every "
        "Cartesia cost figure on the ops rate-card screen is struck at, because that "
        "vendor bills a monthly subscription and a subscription has no per-minute price "
        "until a volume is named. The allotment is bought once for the deployment, so "
        "there is no tenant whose row this could be and it carries no tenant_id: it is "
        "`platform_ai_spend`'s shape and `platform_ai_spend`'s reason, one vendor further "
        "down the call. Holds a month, a vendor name and two NUMERIC counts: no call id, "
        "no transcript, no PII. NOT append-only (see APPEND_ONLY_TABLES) because it is a "
        "counter and not a ledger — every figure is re-derivable from the `usage_events` "
        "rows that produced it, which is how migration f7c2a94e18b3 backfills it."
    ),
    "heal_incidents": (
        "platform-scoped, admin realm only (D-701). One problem the auto-healer is working "
        "on, from detection to resolution: which playbook, which alarm woke it, its state, "
        "attempts and next step, and whether it is shown on the public status page. It "
        "carries a NULLABLE tenant_id and agent_id because most of what the healer repairs "
        "is platform machinery with no client in scope (a dead-letter queue, a voice-platform "
        "outage) and the rest names the one client it is about; a tenant policy would make "
        "the platform incidents unreadable and let a client's session read the operator's "
        "incident history. The client's own view is `heal_client_incidents`, which IS "
        "tenant-isolated. No personal data: ids, codes and an authored public title only."
    ),
    "heal_actions": (
        "platform-scoped, admin realm only, append-only (D-701). Every step any healer "
        "playbook took, skipped or was told to take, the way `audit_log` records every "
        "audited act: one global ledger an operator reads in time order across every client, "
        "so a nullable tenant_id rather than a policy that would split it per tenant. The "
        "detail column is authored by us and written through `core/logging.redact_mapping` "
        "and a 500-character cap (hard rule 6); no payload or transcript text reaches it."
    ),
    "forwarding_test_legs": (
        "platform-scoped, read untenanted (D-746). One outbound leg of a forwarding test, rung "
        "from a platform number in our developer workspace. The shared trial number is one "
        "line for the whole platform, so a free-trial call and a forwarding test must count "
        "each other's live legs across clients under one advisory lock, and the voice "
        "platform's report of a leg arrives before any tenant is known (the calling agent "
        "is ours, not a client's). So the READ is untenanted (`FOR SELECT USING (<guc> IS "
        "NULL)`, c2e8f4a6b9d1) and a tenant session gets only the platform-wide COUNT, "
        "through the SECURITY INVOKER `forwarding_legs_in_use()`; every write is own-tenant "
        "only (`tenant_isolation`, migration f8a2d6c41e95). No personal data: ids, a vendor "
        "call id, answered and seconds; never a number."
    ),
    "live_apply_runs": (
        "platform-scoped, admin realm only (D-720). One pass that brings the live agents in a "
        "scope up to a setting somebody just saved: the platform, one client, or one agent. "
        "It carries a NULLABLE tenant_id and agent_id because a platform pass (an ops console "
        "setting) has no client in scope and the others name the one client they are about; "
        "a tenant policy would make the platform passes unwritable from the worker that "
        "walks every client and would let a client's session read the operator's apply "
        "history. No personal data: ids, setting keys, counts, our refusal codes and an "
        "agent's display name."
    ),
    "engine_switch_runs": (
        "platform-scoped, admin realm only (D-1097). One switch of the deployment's voice "
        "engine and the walk that moves every client's agents across. It carries no tenant_id "
        "because the engine is one platform fact and the walk crosses every client from an "
        "untenanted worker session; each agent is moved under its own tenant session. No "
        "personal data: engine names, counts, and for an agent that could not be moved its "
        "ids, its display name and our own refusal code and words."
    ),
    "platform_alerts": (
        "platform-scoped, admin realm only (D-591). ONE EPISODE OF ONE ALARM: what "
        "`core/alerting.py` raised, how loud it was, when it started, when it was last "
        "seen, how many times, and whether it was mailed. It carries no tenant_id because "
        "an alarm is about this PLATFORM'S machinery and not about a client's data — the "
        "backup chain, the outbox dispatcher, a vendor's FX feed — and a great many alarms "
        "fire with no tenant in scope to write down at all: the SIGTERM handler, the "
        "unauthenticated webhook edge, the host backup relay via `scripts/host_alert.py`. "
        "A decorative tenant_id would be NULL on most rows, arbitrary on the rest (one "
        "`postcall_pipeline_stalled` covers every tenant at once), and would invite a "
        "policy letting a client's session read the platform's incident history.\n\n"
        "WHAT KEEPS IT FROM BEING A LEAK: `detail` and `ids` are written through "
        "`core/logging.redact_mapping` — the same function the alert EMAIL body uses — "
        "before the row is composed, so a phone number in a call site's kwarg is masked "
        "here exactly as it is in the mail (hard rule 6). No payload, no transcript text, "
        "no free-text column an upstream error string reaches unredacted.\n\n"
        "NOT append-only, and the reason is in the model docstring: `occurrences`, "
        "`last_seen_at` and `cleared_at` are the columns the table exists for, and every "
        "figure in it is re-derivable from the ERROR log line `alert()` writes first and "
        "unconditionally. Pruned with the other never-tenant-scoped infra tables by "
        "`workers/retention.prune_reliability_tables`."
    ),
    "webhook_deliveries": (
        "THE ONE THAT WAS MISSING AND MATTERED (P4.6). Forensic trail for every webhook "
        "in and out (SEC-COMP §4). No tenant_id and no policy, and both are deliberate: "
        "an INBOUND engine webhook is recorded BEFORE tenant resolution — that is the "
        "whole point of the record, since a delivery we could not attribute is exactly "
        "the one a breach investigation needs — so there is no tenant to scope it to at "
        "write time.\n\n"
        "WHAT KEEPS IT FROM BEING A LEAK, stated here rather than only in a model "
        "docstring no guardrail reads: it carries `payload_ref`, an OBJECT-STORAGE KEY, "
        "never a payload, and the bytes behind that key are reachable only through "
        "`workers/storage`, which no client-facing route calls for this table. The "
        "OUTBOUND half IS client-visible, and it is scoped THROUGH `outbound_webhooks` "
        "— which is tenant-RLS'd — by joining on `endpoint_id` rather than by a policy "
        "here (migration 4be32bf3d12c). `reason` is an authored refusal code or an "
        "exception TYPE, never vendor prose, because vendor prose can quote the payload "
        "(hard rule 6, and the column's own comment argues it).\n\n"
        "It was absent from this list for the reason absences here are dangerous: it has "
        "no `tenant_id`, so the column-driven sweep never asked about it, and a reviewer "
        "looking for 'what is deliberately not tenant-isolated' would not have found the "
        "table holding references to every lead payload we have ever sent."
    ),
    "outbox_messages": (
        "THE ONE THAT WAS MISSING AND MATTERED MOST, and it is the same omission "
        "`webhook_deliveries` above records one step further in: that table holds a KEY "
        "to a CRM body and carries fifteen lines of justification, while THIS one holds "
        "the body ITSELF and carried none. `payload` is jsonb written by the transactional "
        "outbox (BACKEND-PATTERNS §4), and across its producers it holds a subject's email "
        "address beside a PLAINTEXT password-reset secret (`authn/service.py::"
        "_enqueue_auth_email`, whose docstring records the incident where one sat here for "
        "ninety days) and the entire outbound CRM delivery body — a lead's name, number "
        "and extracted fields (`integrations/service.py`).\n\n"
        "WHY IT CANNOT CARRY A TENANT PREDICATE: the row is written in the SAME "
        "transaction as the domain write but CLAIMED by a dispatcher that has no tenant "
        "context and must scan across every tenant to order the queue by age "
        "(`reliability/service.py::claim_outbox_batch`). A tenant policy would make the "
        "dispatcher unable to see the work it exists to publish, exactly as it would on "
        "`engine_agent_routes`.\n\n"
        "WHAT BOUNDS THE EXPOSURE, stated here rather than left to the model docstring "
        "no guardrail reads: no client-realm route names this table, and the admin-realm "
        "queue view (`ops/routes.py`) projects the JOB NAME and never the payload. The "
        "secret-bearing shape is scrubbed in the SAME statement that flips the status, "
        "not by a later sweep — `tests/outbox_payload_scrub_test.py` is the assertion, "
        "because the ninety-day residue above is what a comment alone bought. What "
        "remains after a successful publish is a delivered CRM body, which "
        "`retention.prune_reliability_tables` removes on the reliability clock."
    ),
    "idempotency_records": (
        "`response_payload` is jsonb holding the REPLAYED BODY of a completed mutating "
        "request (BACKEND-PATTERNS §4), so for a client-realm route it is whatever that "
        "route returned — a lead, a contact list, an agent — and it is therefore tenant "
        "data held inline, registered here for `outbox_messages`' reason rather than "
        "because it is inert.\n\n"
        "It carries no `tenant_id` COLUMN, but it is not unscoped: `scope_key` is part of "
        "the UNIQUE key every lookup matches on (`scope_key, route, method, "
        "idempotency_key`), and the tenant is inside it — so one tenant's replay can never "
        "resolve to another tenant's stored response. That is isolation by the LOOKUP KEY "
        "rather than by a policy, which is why it needs writing down: it is a property of "
        "how the table is queried, and RLS would not restore it if a future caller built "
        "the key differently. `scripts/check_idempotency_scope.py` is the guardrail on "
        "that construction. Rows are short-lived by design — `expires_at` with the "
        "`ix_idempotency_expiry` sweep — so the body does not outlive its replay window."
    ),
    "auth_credentials": (
        "D-165's first-party password store, and it is listed here because it is NOT "
        "tenant-scoped rather than because it is unpoliced — it is the most tightly "
        "policied table in this schema. Identity crosses tenants (one person, several "
        "`memberships`), so a `tenant_id` here would be duplicated or wrong, exactly as "
        "it would be on `users`. What replaces tenant isolation is DENY-BY-DEFAULT: "
        "migration e9a4c1d70b52 gives it FORCEd RLS whose USING and WITH CHECK are both "
        "`current_setting('app.auth', true) = 'on'`, a GUC only "
        "`db/session.credential_session()` sets. A tenant session — including tenant A "
        "asking about tenant B's owner — sees zero rows, which is the cross-tenant "
        "property hard rule 1 asks for, arrived at from the other direction. Holds an "
        "Argon2id hash and no plaintext; the pepper it is hashed under is derived from "
        "PLATFORM_KEK and never touches this database."
    ),
    "auth_sessions": (
        "D-165's opaque server-side sessions, same shape and same reason as "
        "`auth_credentials` above: not tenant-scoped because a session belongs to a "
        "PERSON across every tenant they are a member of, and protected by the same "
        "deny-by-default `app.auth` policy rather than by a tenant predicate. Holds a "
        "SHA-256 fingerprint of the bearer token, never the token, so a database dump is "
        "not a drawer of live cookies; carries ids and instants only — no IP, no "
        "user-agent, no PII."
    ),
    "auth_email_tokens": (
        "D-170's single-use emailed secrets — email verification, password reset, "
        "invitation set-password, and the first-administrator bootstrap (D-171). Not "
        "tenant-scoped for the same reason as the two above: it names a SUBJECT (a person "
        "across every tenant they belong to) or an `invitations` row, never a tenant. "
        "Migration b3d9f6a2c815 gives it the identical FORCEd deny-by-default policy on "
        "`app.auth`, so a tenant session — including tenant A asking about tenant B's "
        "owner — sees zero rows. Holds an HMAC of the token under a PLATFORM_KEK-derived "
        "key that never touches this database, so a dump is not a drawer of live reset "
        "links; the plaintext exists only in the email. The `purpose` is inside that "
        "MAC's domain, so a verification token cannot be redeemed as a password reset."
    ),
    "auth_otp_challenges": (
        "D-170's one-time codes — and since the second factor IS the emailed code rather "
        "than TOTP, this is the table the admin realm's MFA rests on. Not tenant-scoped "
        "for the same reason as its three siblings above (it names a subject, not a "
        "tenant) and carries the same FORCEd deny-by-default `app.auth` policy. It is "
        "the most sensitive of the four relative to its entropy: a six-digit code is ~20 "
        "bits, which is why `code_hash` is an HMAC under a key outside this database "
        "rather than a bare digest — 900,000 candidates is a rainbow table an attacker "
        "builds in a second, and that is precisely the defect this design was written to "
        "avoid. Carries no address and no PII: a subject id, a purpose, a MAC, two "
        "instants and an attempt count."
    ),
}

# INSERT-only ledgers (hard rule 4): immutability triggers in the migration.
APPEND_ONLY_TABLES = [
    "usage_events",
    # A settlement attempt that refused, at the instant it refused (D-592). Append-only for
    # `usage_events`' reason applied to the hole beside it: the row exists precisely because
    # a leg could NOT reach that ledger, and an UPDATE could only ever rewrite why. A later
    # attempt that succeeds writes `usage_events` rows; "this call was unmetered until the
    # CDR arrived" stays true afterwards, which is the fact an operator needs once the
    # invoice is out.
    "call_metering_refusals",
    "consent_ledger",
    "audit_log",
    # A calling-number declaration and its withdrawal are two rows, never one row edited
    # (migration e5c1a70b93f4): the record of what was declared while a call was placed.
    "autodialer_notices",
    # When WHYB Voice filed a client's numbers (migration c4e1a9b7d305): a correction is a new
    # filing, never an edit of the evidence of the first.
    "a2p_number_filings",
    "credit_ledger",
    "one_time_charges",
    # A paid monthly platform fee (D-707). Append-only for `credit_ledger`'s reason: it is
    # money received, and a correction is a refund handled outside it, never an edit.
    "monthly_fee_payments",
    # An issued invoice. Append-only because an issued document never changes: a
    # correction is a new document, and an edit would re-date or re-number one a client
    # has already filed.
    "issued_invoices",
    # A withdrawn WhatsApp alert opt-in is a NEW row, never an edit of the grant it
    # supersedes: DPDP §6(6) requires withdrawal to be as easy as consent, not that it
    # erase the evidence of the consent that was live when we sent last month's alerts.
    "whatsapp_alert_optin_ledger",
    # A national-DND scrub is evidence that a list was clean at an instant. An UPDATE
    # that moved `scrubbed_at` forward would launder a stale scrub into a fresh one and
    # a DELETE would erase the basis for calls already placed; a correction is a new run
    # under the provider's new reference.
    "preference_scrub_runs",
    # A client's recorded decision to dial outbound commercial calls from an ordinary DID.
    # Unwritten since D-775; kept with its rows and triggers until the release that drops
    # the table (hard rule 8). Append-only for consent_ledger's reason: it is evidence of
    # what a named person accepted on a date.
    "outbound_sender_attestations",
    # Whose connection a bought number is. Immutable for the reason the table exists: a
    # holder edited after a number was registered would leave the operator's record of who
    # owns the connection and ours disagreeing, and only theirs counts.
    "number_holders",
    # What an operator attested a number-month costs a client, in INR. A rate change is a
    # new row because `phone_numbers.client_inr_per_month` froze the figure a number was
    # sold at, and editing the rate in place would make that frozen figure unexplainable.
    "number_price_attestations",
    # Vendor credentials, versioned (PLATFORM-CONFIG §5). A new value is a new VERSION so
    # that "which key was live when this call was billed?" stays answerable a year later.
    # Its trigger is NOT the blanket `whyb_forbid_mutation` the others carry: a KEK
    # rotation must re-wrap historical DEKs in place, or the retired KEK could never be
    # removed from the environment. The trigger permits exactly `dek_wrapped`,
    # `dek_nonce`, `kek_version` and `retired_at` to change and RAISEs on everything else
    # including every DELETE — migration b8e3f2a71c04 argues it and records the rejected
    # alternative.
    "platform_secrets",
    # Operator-attested model prices, effective-dated (PLATFORM-CONFIG §5). A correction is
    # a NEW effective-dated row so that "which price was live when this month's minutes ran"
    # stays answerable for a re-rendered invoice. Unlike platform_secrets there is NO
    # rewrap exception: the blanket `whyb_forbid_mutation` applies, so every column is
    # immutable once written and there is no UPDATE this table ever needs.
    # What an operator attested about a provider's data-use terms for the dashboard assist
    # leg (D-477). Append-only for platform_model_prices' reason: "what did we believe, on
    # whose word, when we let a client's screen content reach this vendor" must stay
    # answerable after the fact, and a row somebody could edit answers it with today's belief.
    "platform_dashboard_data_use",
    # The in-call twin (D-839): what was believed, on whose word, when callers' speech went
    # through our key to this vendor.
    "platform_in_call_data_use",
    "platform_model_prices",
    # The attested TTS price (D-547). Append-only for `platform_model_prices`' reason,
    # one vendor further down the call: a figure somebody could edit would silently
    # re-price a month whose Cartesia characters have already been metered against it.
    "platform_tts_prices",
    # The attested monthly PLAN FEE (D-547 Phase D.3). Append-only for its per-character
    # twin's reason: a fee somebody could edit would silently restate what a closed month
    # cost us, on the one board that compares it against what our own meter attributed.
    "platform_tts_plan_fees",
    # The attested rupee price of an INR-billed platform LLM (Sarvam). Append-only for
    # `platform_tts_prices`' reason: an editable figure would re-price tokens already metered.
    "platform_inr_llm_prices",
    # The attested per-minute engine price (D-678). Append-only for `platform_tts_prices`'
    # reason: an editable figure would silently re-price minutes already metered against it.
    "platform_engine_minute_prices",
    # The attested fees and number rent (D-840). Append-only for
    # `platform_engine_minute_prices`' reason: they are multiplied into rows already metered.
    "platform_cost_attestations",
    # The recorded per-minute band of an engine's own model. Append-only for
    # `platform_engine_minute_prices`' reason: the band decides which rate a minute is sold at,
    # and an editable row would rewrite what a past publish was priced against.
    "platform_engine_model_bands",
    # The ADMIN copilot's own AI spend (D-499). Append-only for `usage_events`' reason
    # rather than `platform_model_prices`': it is a LEDGER of money already paid to a
    # provider, and `platform_ai_spend` is the counter derived from it. A row somebody
    # could edit would let this month's platform brake be talked down after the fact.
    "platform_ai_usage",
    # Acceptance of a legal document is CONTRACT FORMATION, not consent: there is no
    # withdrawal row and no status column, because a client who ends the engagement does
    # not un-accept the terms they operated under last month. An UPDATE could only ever
    # rewrite which version somebody agreed to, which is the one fact the row exists to
    # fix in place; a DELETE erases the evidence for the period it covers.
    # The pulled USD/INR rate (migration b6f21d9c4e07). `usage_events.meta.fx_rate` records
    # what a call was costed at; this table is the only thing that can say where that
    # number came from. An UPDATE would let today's correction rewrite the input to a bill
    # rendered and paid last quarter, which is not a correction but a rewrite of the
    # evidence — a superseding observation is a NEW row, and the newest publication wins.
    "fx_rate_observations",
    # The published self-serve list rate, effective-dated (D-492). Append-only for
    # `platform_model_prices`' reason, one surface closer to the client: a closed month's
    # statement is DERIVED, so a rate row somebody could edit would silently re-price a
    # month the client already paid for out of their wallet. A correction is a new row at a
    # later instant, and the blanket `whyb_forbid_mutation` applies with no carve-out.
    "platform_list_rates",
    # Withdrawing a scheduled card (D-550). Append-only for `platform_list_rates`' reason,
    # inverted: the rate rows cannot be deleted, so this row is the only thing standing
    # between a cancelled card and every reader resolving it. An UPDATE or DELETE here
    # un-withdraws a price change nobody approved, retroactively and silently.
    "platform_list_rate_cancellations",
    "legal_acceptances",
    # The no-cold-calls pledge (D-692): who accepted which version, when, over which text.
    # A consent record for `legal_acceptances`' reason — an edited acceptance proves nothing.
    "outbound_pledge_acceptances",
    # The owner turning Pip on (D-788), for the pledge's reason one line up.
    "copilot_consents",
    # The engine-facing config snapshot and the worker's report of what it loaded (D-592,
    # migration d4e1c7a09b35). Append-only for `platform_model_prices`' reason, pointed at
    # EVIDENCE instead of money: a version somebody could edit would let today's
    # configuration rewrite what a worker attested to last week, and an editable
    # attestation is a witness that can be told what it saw — which is the entire property
    # these two tables exist to provide once there is no vendor left to disagree with us.
    # A correction is a new attestation at a later `observed_at`; a config change is a new
    # version. The blanket `whyb_forbid_mutation` applies with no carve-out.
    "agent_config_versions",
    "agent_config_attestations",
    # Every step the auto-healer took (D-701). A record of automatic action on clients'
    # lines is evidence; an editable one is not. Corrections are new rows.
    "heal_actions",
    # The founder's spoken-style review (D-744): who approved which words for a language and
    # when a reviewed set was published. A change is a new revision, never an edit.
    "spoken_style_revisions",
    "spoken_style_publications",
    # The founder's edits to the words the call checks listen for (G-C2), for the spoken
    # style's reason: who changed which list and when. A change is a new revision.
    "call_word_revisions",
    # A Follow-up's published steps (D-940): a run finishes on the version it started on,
    # which holds only if a version cannot change under it. A change is a new version.
    "follow_up_versions",
    # What happened at each step of a run (D-940): ids and short codes, the record a client
    # reads on the Runs tab and the key that makes a worker retry a no-op.
    "follow_up_run_events",
]
