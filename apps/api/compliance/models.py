"""Compliance & audit (DATA-MODEL §9). consent_ledger and audit_log are INSERT-only
(immutability triggers in the migration). audit_log additionally carries the tamper-
evident hash chain (BACKEND-PATTERNS §7): prev_hash/entry_hash filled by the writer
under a Redis lock; the chain head lives in Redis."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from apps.api.db.base import Base, PKMixin, TimestampMixin

CONSENT_PURPOSES = ("recording", "callback", "marketing", "messaging")
# The purpose that governs business-initiated MESSAGING (migration c2f7a91b4e63).
# Named once, here, because three layers switch on the same string — the CHECK
# constraint, `compliance/consent.py`'s reads and writes, and the WhatsApp campaign
# escalation in `workers/whatsapp.py`. It was previously a private constant in the
# worker; a literal that must match a database constraint belongs beside the column.
MESSAGING_PURPOSE = "messaging"
# The purpose that governs whether we may TELEPHONE this person. Named here for
# `MESSAGING_PURPOSE`'s reason and one more: it was a bare `'callback'` literal in three
# unrelated places — the dial gate's read (`compliance.service.check_dispatch`), the
# web-form decline (`ingest.service`) and this CHECK — and the ledger had a reader and a
# DECLINE writer for it but no affirmative writer at all, so the gate's `granted` branch
# could never fire. `compliance.consent.record_call_consent` is that writer.
CALLBACK_PURPOSE = "callback"
# HOW a consent statement was obtained. Never "assumed", never "implied", never
# inferred from a campaign list — see the migration docstring for what each member must
# be able to evidence. `staff_recorded_request` is CHECK-barred from `granted`: a client
# employee may record that somebody asked to stop, never that somebody agreed to start.
CONSENT_SOURCES = (
    "inbound_call_verbal",
    "web_form_optin",
    "offline_form_optin",
    "whatsapp_inbound_message",
    "staff_recorded_request",
    # The one basis that is not a thing the PERSON said or did: the business announced
    # the recording at the top of the call and the caller went on speaking (migration
    # d7f2a94c61be). It has its own name precisely because the four above do not
    # describe it — filing it as `inbound_call_verbal` would be a false statement about
    # how the record was obtained, which is what this tuple's "never assumed, never
    # implied" is for. Whether this basis SUFFICES is OPERATIONS §2 gate 37(a) and is
    # with an advocate; the row is the artefact, not the answer.
    "in_call_recording_notice",
    # The voice agent asked "Shall I send this on WhatsApp to this number?" during the call
    # and the caller's answer was reported by the agent's model through the WhatsApp action
    # (D-784). Its own name rather than `inbound_call_verbal` because nobody at the business
    # heard it and the call may have been placed by us: the record says exactly how it was
    # obtained, and `compliance/spoken_consent.py` checks it against the transcript after the
    # call. Like `inbound_call_verbal`, a grant must name the call.
    "in_call_agent_question",
    # The person's own enquiry to this business on a listing portal (IndiaMART, 99acres,
    # MagicBricks, Housing.com), delivered to us by the portal (D-942). A "relationship"
    # under TCCCPR cl.2(bb)(ii): calls are permitted for seven days from a written or digital
    # inquiry kept in verifiable form, so the grant carries the portal's enquiry id and
    # expires `INQUIRY_CONSENT_WINDOW_DAYS` after the enquiry.
    "portal_enquiry",
)
#: Sources only the platform writes, never a client through the consent screen: the agent's
#: in-call question is recorded by the WhatsApp action, with the call it was asked on, and a
#: portal enquiry by the lead-source receiver, with the portal's own enquiry id.
AGENT_RECORDED_CONSENT_SOURCES = ("in_call_agent_question", "portal_enquiry")
#: Sources whose grant was spoken on a call and so must name that call.
CALL_BOUND_CONSENT_SOURCES = ("inbound_call_verbal", "in_call_agent_question")
WITHDRAWAL_ONLY_CONSENT_SOURCES = ("staff_recorded_request",)
# Sources that describe ONE purpose and may never be spent on another. DPDP §6's purpose
# limitation is why `purpose` is a column at all, and a notice about recording is not a
# permission to message or to dial. Mirrored by `ck_consent_ledger_recording_notice_scope`;
# the constraint is the guarantee, this is the refusal a caller can act on.
RECORDING_ONLY_CONSENT_SOURCES = ("in_call_recording_notice",)
#: The purpose that records what a caller was told about being recorded.
RECORDING_PURPOSE = "recording"
# A one-member tuple's repr ends in a comma, which is a syntax error inside SQL's
# `IN (...)`. Rendered explicitly so the mirrored CHECK below stays valid SQL however
# many members this grows to.
_WITHDRAWAL_ONLY_SQL = ", ".join(repr(source) for source in WITHDRAWAL_ONLY_CONSENT_SOURCES)
# DLT Principal Entity registration, as the registrar's own lifecycle (SEC-COMP §1/§3).
# `not_started` exists so a row can say "we have not begun" without being absent —
# absence and "pending" are different facts to an operator chasing an onboarding step.
PE_REGISTRATION_STATUSES = ("not_started", "submitted", "active", "suspended", "rejected")
# The PE→TM authorisation: the client (PE) naming WHYB Voice (TM) as permitted to place
# calls on their behalf. Separate from the PE's own status because it fails separately:
# a perfectly registered entity that never linked us is a different to-do item.
TM_LINK_STATUSES = ("not_linked", "pending", "active", "revoked")
# Subscriber KYC for a telecom connection (migration a3f6b1e02d95). The lifecycle of
# OUR verification, not a registrar's: `submitted` is the client having given us
# something, `in_review` an operator working it, `verified` the only state that opens
# number provisioning. `expired` exists because a verification goes stale — an entity
# is struck off, a GST registration is cancelled — and "was true in 2026" is not the
# question the gate asks.
KYC_STATUSES = ("not_started", "submitted", "in_review", "verified", "rejected", "expired")
# The one state that satisfies the gate. Named so the gate, the route and the CHECK
# cannot drift into three different spellings of the same idea.
KYC_VERIFIED = "verified"
# How the subscribing business is constituted. Drives WHICH document we should be
# looking at (a proprietorship has no CIN), and it is what the licensee's CAF asks.
KYC_ENTITY_TYPES = (
    "sole_proprietorship",
    "partnership",
    "llp",
    "private_limited",
    "public_limited",
    "trust_or_society",
    "huf",
)
# ENTITY registries only — see the migration. Every member identifies a BUSINESS in a
# public register; none identifies a natural person, which is what keeps `document_ref`
# out of DPDP scope and out of hard rule 6's reach. Aadhaar and personal PAN are absent
# on purpose and there is a CHECK constraint standing behind that absence.
KYC_DOCUMENT_KINDS = ("cin", "llpin", "gstin", "udyam", "shop_establishment", "trade_licence")
# WHO performed a verification (D-635). `operator` is D-47's path — a person at WHYB Voice
# against a public registry — and `aggregator` is the client authenticating themselves
# with a licensed intermediary. It is the DISCRIMINANT of
# `ck_kyc_records_verified_names_its_evidence`, not a label: each source has to name its
# own evidence, so a row that cannot say which it is can never be `verified`.
KYC_VERIFICATION_SOURCES = ("operator", "aggregator")
# WHICH licensed aggregator attested an identity. Stored rather than assumed because a
# reference is meaningless without knowing whose it is. `fake` is the in-house adapter,
# present for the same reason
# `engine/fake.py` is a shipped adapter: no vendor's DigiLocker contract is readable from
# this environment, so it is the only thing that can exercise the seam end to end, and a
# result it produces has to be storable or the test proves nothing about the write.
KYC_PROVIDERS = ("setu", "digio", "cashfree", "sandbox", "fake")
# The vocabularies of `carrier_compliance_applications` (migrations c7a4f9e15b03,
# d4a7b2c91e30), kept for the ORM's CHECKs while the table is kept (hard rule 8).
CARRIER_APPLICATION_STATUSES = (
    "not_started",
    "documents_required",
    "submitted",
    "accepted",
    "rejected",
    "expired",
)
# Historical values, mirroring the table's CHECK. `carrier` is NOT NULL, so a `vobiz` row has
# no value to become; the value goes when the table does (D-950).
CARRIER_APPLICATION_CARRIERS = ("plivo", "vobiz")
CARRIER_APPLICATION_DOCUMENT_KINDS = (
    "gst_certificate",
    "certificate_of_incorporation",
    "udyam_registration",
)
# The retired first-campaign review (D-51, removed by D-783; migration c4d9e18a72b6). Exactly
# the two things a human can decide — "not reviewed yet" is the ABSENCE of a row, not a
# third status, because a stored `pending` could disagree with the absence and every
# gate would have to treat the two identically anyway.
FIRST_CAMPAIGN_REVIEW_STATUSES = ("approved", "rejected")
# WHO decided. `migration_backfill` exists so a row with no operator is self-describing
# rather than an anonymous release with the name left off — see the migration.
FIRST_CAMPAIGN_DECISION_SOURCES = ("operator", "migration_backfill")
CONSENT_STATUSES = ("granted", "declined", "withdrawn")
# The CLIENT-side WhatsApp opt-in (migration e6b2d94f31a7) — our own customer's owner
# agreeing to receive hot-lead alerts from the WHYB Voice WABA. Deliberately a separate
# vocabulary from `CONSENT_STATUSES` above, which describes a CONSUMER's statement about
# a client's messages: there is no `declined` here because nobody asks a client on our
# behalf and records the no — an owner who has not opted in simply has no row, and
# absence is the default of the world.
ALERT_OPTIN_STATUSES = ("granted", "withdrawn")
# HOW the agreement was obtained. The asymmetry is argued in the migration: a self-serve
# row must have been recorded BY its own subject, an operator's row must name the
# operator and the document. Both are grant-capable; neither may be unevidenced.
ALERT_OPTIN_CHANNELS = ("self_serve_console", "operator_recorded")
# The one channel a client owner can reach themselves. Named so the route, the CHECK and
# the service cannot drift into three spellings of the same idea.
ALERT_OPTIN_SELF_SERVE = "self_serve_console"
ALERT_OPTIN_OPERATOR = "operator_recorded"
# The `dnc_list.source` values a CLIENT may delete from their own suppression list, and
# therefore the ONE definition of how STRONG a suppression is. `manual` means "somebody
# in this office typed it" and a mistyped digit has to be fixable; every other source
# records a CONSUMER's own request, which an account that can delete it can un-hear
# (TCCCPR: no re-solicitation of an opted-out subscriber for ninety days).
#
# It lives HERE, beside `DncEntry`, rather than in `compliance/dnc.py` where it was
# written, because two modules need it and they cannot import each other: `dnc.py`
# normalises through `ingest.service`, which imports `compliance.service`, so
# `compliance.service` importing `dnc.py` would close a cycle. `dnc.REMOVABLE_SOURCES`
# re-exports this name and stays the vocabulary the routes speak.
DNC_REMOVABLE_SOURCES: tuple[str, ...] = ("manual",)
# What a client reads on a call-back a suppression called off. It says what happened
# rather than naming the rule, for the reason every client-facing sentence in this tree
# does: "refused (dnc)" is our vocabulary and a person reads their screen, not our enum.
# The GATE writes its own DNC sentence on a call-back it refuses at fire time; this is the
# wording for the ones stopped days earlier, which never reach the gate at all.
#
# HERE rather than in `compliance/dnc.py` where it was written, for the reason stated
# above `DNC_REMOVABLE_SOURCES`: both `dnc.add_numbers` and `compliance.service.add_to_dnc`
# call the promise off now, and `compliance.service` cannot import `dnc.py` without closing
# the `ingest.service` cycle. One sentence for both doors is the point — a client reading
# their Call-backs screen must not be able to tell which writer suppressed the number.
CALLBACK_SUPPRESSED_REASON = (
    "This number was added to your do-not-call list, so we did not ring them back."
)
# ...and what a client reads on a call-back the person's own WITHDRAWN PERMISSION called
# off. A second sentence rather than a second use of the one above, because the two are
# different facts with different remedies: a do-not-call entry is something this account
# holds and can look at, a withdrawn consent is the person's own later word on a ledger
# nobody can edit. Telling a client "we added them to your do-not-call list" when nobody
# did would send them to a screen where the number is not there.
#
# It says what happened and not the rule, for `CALLBACK_SUPPRESSED_REASON`' reason: the
# gate writes "This person has not agreed to be called" on a call-back it refuses at fire
# time, and this is the wording for the ones stopped the moment the record was made.
CALLBACK_CONSENT_WITHDRAWN_REASON = (
    "This person's permission to be called was withdrawn, so we did not ring them back."
)

#: How long a consent a lead form recorded authorises calls: the inquiry window. TCCCPR
#: Third Amendment (18 Sep 2026) permits commercial calls based on a customer's written or
#: digital inquiry for 7 days from it — REPORTED, an access provider's summary of TRAI
#: press release No. 119/2026, `docs/evidence/trai-tcccpr-third-amendment-2026-09-18.md`.
#: Applied only where we witnessed the inquiry; a consent a client asserts from before it
#: reached us is gate 60's open question, not this window.
INQUIRY_CONSENT_WINDOW_DAYS = 7
#: How long a consent recorded from an APPLICATION authorises calls (D-943): TCCCPR Third
#: Amendment 2026 (05 of 2026, 18 Sep 2026) cl.2(bb)(iii), "an application by the recipient
#: within the preceding three months" — official text as read from the TRAI PDF in
#: `docs/research/research_notes/Calevate market and technology edge/india_regulation.md` §1
#: (30 Oct 2026). Calendar months, not 90 days: the regulation says months.
APPLICATION_CONSENT_WINDOW_MONTHS = 3
#: What a lead source's submissions ARE, declared by the client per source (D-943). An
#: `inquiry` is a question about the business; an `application` is the person asking to
#: become a customer — an admission, loan, membership or job application form. The basis
#: picks the window above, and nothing else.
LEAD_CONSENT_BASES = ("inquiry", "application")
#: After a person says no, or takes back a yes, the business may not ask them again for
#: this long (D-943): TCCCPR Second Amendment 2025 (1 of 2025) Schedule I item 2(2)(g),
#: re-acquisition "only after 90 days" — official text, same research note §1.
RECONSENT_LOCKOUT_DAYS = 90
#: How long a business has to answer a data principal's rights request (D-943): DPDP Rules
#: 2025, 90 days — official, PIB backgrounder of 17 Nov 2025 as read in the same note §3.
#: The fiduciary duties commence about 13 May 2027 (SECONDARY; a proposed 12-month
#: compression would make it 13 Nov 2026 and is UNKNOWN as of 30 Oct 2026).
RIGHTS_RESPONSE_DAYS = 90
#: When an open request starts appearing in the client's attention queue and the
#: operators' alarm: ours, not the law's — two weeks to act before the deadline.
RIGHTS_REMINDER_DAYS = 14
#: The rights a data principal may exercise under DPDP §11-§14 that a client logs here.
RIGHTS_REQUEST_KINDS = ("access", "correction", "erasure", "nomination", "grievance")
#: How the request reached the business.
RIGHTS_REQUEST_CHANNELS = ("phone", "email", "whatsapp", "letter", "in_person", "other")
RIGHTS_REQUEST_STATUSES = ("open", "answered", "refused")
#: What answering it consisted of. `exported`/`erased` are the platform's own machinery
#: (`compliance/export.py`, `compliance/deletion.py`); the rest the business did itself.
RIGHTS_REQUEST_OUTCOMES = (
    "exported",
    "erased",
    "corrected",
    "nominated",
    "explained",
    "identity_not_confirmed",
    "not_held",
)
# The categories a tenant may set a retention period for. Mirrors
# `ck_retention_policies_category_enum` — the CHECK is the source of truth and this
# tuple must not drift from it (DATA-MODEL §9, §10).
#
# `engine_payload` and `kb` are D-179 (migration c4d1f7b83e26), and each closes a store
# of personal data that sat outside every policy a tenant could set: the archived raw
# vendor document behind `calls.engine_payload_ref` (LEGAL-SURFACE F-2) and superseded
# knowledge-base versions (F-3). Both are swept by `apps/workers/retention.py`, which is
# where the arms and their reasoning live.
#
# `campaign_contact` is deliberately still absent, and it no longer means what it used to
# mean. It used to record a GAP — a client's uploaded contact list had no clock at all, and
# the number for one was the founder's to give. The gap is closed without widening this
# tuple: `campaign_contacts` now expires on the `lead` clock and `scheduled_callbacks` on
# the `transcript` clock (`workers/retention.DERIVED_COPIES` carries the argument for each).
# Riding a period the client has already agreed to and we already publish beats minting a
# category around a number nobody has given (hard rule 11), and a new value here would also
# need a label in `compliance/caller_notice._CATEGORY_LABELS` — which renders only the
# categories it knows — or it would be missing from the document callers read.
#
# A founder who later wants a SHORTER, dedicated period for an uploaded list is one value
# here, one seed row, one migration and one arm; what is gone is the state where those rows
# aged out never.
DATA_CATEGORIES = (
    "recording",
    "transcript",
    "lead",
    "consent_log",
    "engine_payload",
    "kb",
    # What the in-app copilot remembers (migration d4a9c17e6b02). A CATEGORY rather than a
    # new mechanism: `retention_policies` already IS "a per-tenant TTL a client agreed to,
    # swept nightly", and `kb`/`engine_payload` joined it the same way (D-179).
    #
    # DELIBERATELY ABSENT from `compliance/caller_notice._CATEGORY_LABELS`, which generates
    # a CALLER-facing document. These rows are a client's own staff talking to their own
    # console; printing their retention period in a notice to that client's callers would
    # describe data those callers are not the subject of. `consent_log` is already omitted
    # there for its own reason, so the omission is a pattern rather than a gap.
    "copilot_memory",
    # What an AGENT remembers about a CALLER between calls (D-507, migration e1a4d70c9b52).
    # A category rather than a share of `transcript`'s, because the question it answers is
    # a different one: not "how long may we keep what was said on this call" but "how long
    # may we remember this person between calls". 180 days and `delete`, `copilot_memory`'s
    # pair — and unlike that one it IS a caller-facing period, so it belongs in
    # `compliance/caller_notice._CATEGORY_LABELS` rather than being omitted from it.
    "caller_memory",
)
RETENTION_ACTIONS = ("delete", "anonymize")
#: `api_key`: a tenant API key acting on the public surface (D-1047).
ACTOR_TYPES = ("admin", "user", "system", "api_key")


class ConsentLedgerEntry(PKMixin, Base):
    """What a person agreed to, and how we know. INSERT-only (hard rule 4).

    A withdrawal is a NEW row with `status='withdrawn'`, never an UPDATE of the grant;
    the current state of a (tenant, phone, purpose) is the LATEST row for it. The
    `consent_ledger_append_only` trigger enforces that at the database, not here.

    The constraints below mirror migration `c2f7a91b4e63` — the CHECKs are the source of
    truth and this tuple must not drift from them (DATA-MODEL §10).
    """

    __tablename__ = "consent_ledger"
    __table_args__ = (
        CheckConstraint(f"purpose IN {CONSENT_PURPOSES!r}", name="purpose_enum"),
        CheckConstraint(f"status IN {CONSENT_STATUSES!r}", name="status_enum"),
        CheckConstraint(
            f"consent_source IS NULL OR consent_source IN {CONSENT_SOURCES!r}",
            name="source_enum",
        ),
        # "Consent is captured with a SOURCE, never assumed", as a constraint rather
        # than a convention: a messaging row that cannot say how it was obtained is not
        # written at all.
        CheckConstraint(
            f"purpose <> {MESSAGING_PURPOSE!r} OR consent_source IS NOT NULL",
            name="messaging_names_its_source",
        ),
        # The recording-notice basis is confined to the purpose it describes and names
        # the call it was given on (migration d7f2a94c61be). Both halves are one
        # protection: it can never be spent as a messaging opt-in or as permission to
        # dial, and it always points at the conversation it is evidence about.
        CheckConstraint(
            "consent_source IS DISTINCT FROM 'in_call_recording_notice' "
            f"OR (purpose = {RECORDING_PURPOSE!r} AND call_id IS NOT NULL)",
            name="recording_notice_scope",
        ),
        # A grant is evidenced, is never asserted by staff on the subject's behalf, and
        # if it was spoken it names the call it was spoken on. Withdrawals are exempt:
        # consent must be evidenced, a refusal must never be obstructed.
        CheckConstraint(
            "consent_source IS NULL OR status <> 'granted' OR ("
            "evidence IS NOT NULL "
            f"AND consent_source NOT IN ({_WITHDRAWAL_ONLY_SQL}) "
            "AND (consent_source NOT IN ('inbound_call_verbal', 'in_call_agent_question') "
            "OR call_id IS NOT NULL))",
            name="granted_consent_carries_evidence",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    call_id: Mapped[UUID | None] = mapped_column(ForeignKey("calls.id", ondelete="RESTRICT"))
    phone_e164: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    # Nullable because every row written before c2f7a91b4e63 has no answer, and
    # inventing one would be a fabricated compliance artefact. The CHECK above makes it
    # mandatory exactly where it is knowable: `purpose = 'messaging'`.
    consent_source: Mapped[str | None] = mapped_column(Text)
    captured_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    # An EXPLICIT expiry the capturing record set, and NULLABLE on purpose: absent means the
    # grant carries no stated end-date, not "expired". The dial gate honours a past
    # `expires_at` (refusing the call) but imposes NO default window on an absent one — a
    # default validity window for voice consent is counsel's decision, not code's
    # (LEGAL-OPS-PLAYBOOK §10.7/§20). Distinct from the messaging leg, whose expiry is a
    # DERIVED 365-day window in `consent.py`; there the freshness control is the window,
    # here it is the per-tick DND/DLT re-scrub, so an explicit column is all the gate needs.
    expires_at: Mapped[datetime | None] = mapped_column(nullable=True)
    evidence: Mapped[dict[str, object] | None] = mapped_column(JSONB)  # e.g. transcript span
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class WhatsAppAlertOptIn(PKMixin, Base):
    """A named person at a client agreed to receive WhatsApp alerts from OUR WABA.

    The client-side twin of `ConsentLedgerEntry`'s `messaging` purpose, and deliberately
    a different table: that ledger holds a CONSUMER's statement about being messaged by
    a client, keyed to the number a client's caller rang from. This holds our own
    contracting counterparty's statement about being messaged by US. Different party,
    different fiduciary, different regime — Meta's opt-in policy plus DPDP, with no
    TRAI/DLT leg at all, because a service notification to a paying customer about their
    own account is not commercial traffic to a subscriber.

    INSERT-only (hard rule 4). A withdrawal is a NEW row with `status='withdrawn'`; the
    current state of a (tenant, user, phone) is the LATEST row for it, and the
    `whatsapp_alert_optin_ledger_append_only` trigger enforces that at the database.
    The grant it supersedes survives, because "were we allowed to send that alert in
    March?" is a question asked in April.

    **There is no expiry column and that is a decision, not an omission** — the migration
    argues it. The consumer ledger's 365-day window stands in for a relationship we
    cannot observe; here the relationship is observable on every send, so the expiry is
    structural: the row names the `user_id` (so an owner handover does not inherit it)
    and the `phone_e164` it was given for (so a changed number fails closed), and
    `resolve_destination` already excludes deactivated users and non-owners. A clock
    would switch a client's hot-lead alerts off on a day nobody is watching, which is
    the failure the feature exists to prevent.

    The constraints below mirror migration `e6b2d94f31a7` — the CHECKs are the source of
    truth and this tuple must not drift from them (DATA-MODEL §10).
    """

    __tablename__ = "whatsapp_alert_optin_ledger"
    __table_args__ = (
        CheckConstraint(f"status IN {ALERT_OPTIN_STATUSES!r}", name="status_enum"),
        CheckConstraint(f"channel IN {ALERT_OPTIN_CHANNELS!r}", name="channel_enum"),
        # The three things Meta expects a business to produce when a number is
        # challenged, as a constraint rather than a convention: the wording the person
        # agreed to, and — per channel — who stands behind the record. A self-serve
        # grant nobody's own subject recorded, and an operator grant with no document,
        # are both unrepresentable. Withdrawals are exempt: consent must be evidenced, a
        # refusal must never be obstructed.
        CheckConstraint(
            "status <> 'granted' OR (notice_version IS NOT NULL AND ("
            f"(channel = {ALERT_OPTIN_SELF_SERVE!r} AND recorded_by_user_id = user_id) "
            f"OR (channel = {ALERT_OPTIN_OPERATOR!r} AND recorded_by_admin_id IS NOT NULL "
            "AND evidence IS NOT NULL)))",
            name="granted_optin_is_evidenced",
        ),
        # Exactly one accountable recorder. Neither is an anonymous consent record; both
        # is two parties for one act, which resolves to neither.
        CheckConstraint(
            "(recorded_by_user_id IS NULL) <> (recorded_by_admin_id IS NULL)",
            name="names_one_recorder",
        ),
        # The read: latest row for one (tenant, user, phone). Declared with a DESC
        # ordering and an INCLUDE, so autogenerate cannot faithfully diff it; the
        # migration is the source of truth for its existence.
        Index(
            "ix_whatsapp_alert_optin_current",
            "tenant_id",
            "user_id",
            "phone_e164",
            text("captured_at DESC"),
            text("created_at DESC"),
            postgresql_include=["status"],
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    # WHOSE agreement. An opt-in is obtained from the person who receives the messages,
    # so a handover of the owner role does not carry it.
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # The number it was given FOR — the subject of the statement, not a second copy of
    # `users.phone`. Compared against the live number at send time.
    phone_e164: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    channel: Mapped[str] = mapped_column(String, nullable=False)
    # WHICH wording they agreed to (`whatsapp_optin.ALERT_NOTICE_VERSION`). Pinned by
    # version rather than copied, so the notice lives in one place and the row records
    # which one was shown.
    notice_version: Mapped[str | None] = mapped_column(Text)
    captured_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    recorded_by_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    recorded_by_admin_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT")
    )
    # A REFERENCE to what an operator's record rests on (onboarding pack, ticket id),
    # never the document itself.
    evidence: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class DncEntry(PKMixin, Base):
    """Do-not-call list (DATA-MODEL §9). `tenant_id IS NULL` = a GLOBAL entry.

    Two scopes in one table, as documented, with a deliberately asymmetric RLS policy
    (see the migration): a tenant can READ global entries — it must, or a nationally
    suppressed number would still be dialled — but can only WRITE its own. Creating a
    global entry is not a TENANT-reachable operation at all; migration `a1c8e40f27b9`
    makes it an OPS-reachable one, by widening WITH CHECK for sessions that carry no
    `app.tenant_id` and for nothing else.

    **A global entry is an ABSOLUTE platform-wide suppression** — a regulator or TSP
    instruction naming a number, or our own permanent refusal to dial it — and it is
    NOT the national customer preference register. NCPR preferences are category-scoped
    (a fully-blocked subscriber still receives transactional communication) and expire
    daily, so they cannot be represented by a row the gate reads as "never, for anyone".
    That half of SEC-COMP §3 is `PreferenceScrubRun` below.

    Additions must propagate BEFORE the next dispatch tick (hard rule 5), which is why
    the check reads this table live on every dispatch path rather than caching it.
    """

    __tablename__ = "dnc_list"
    __table_args__ = (
        CheckConstraint("scope IN ('global', 'tenant')", name="scope_enum"),
        CheckConstraint(
            "(scope = 'global' AND tenant_id IS NULL) "
            "OR (scope = 'tenant' AND tenant_id IS NOT NULL)",
            name="scope_matches_tenant",
        ),
        # Constrains TENANT rows only, and always did: Postgres treats NULLs as distinct
        # in a unique index, so this never once applied to a global row. The partial
        # index that does is declared with a predicate and therefore lives in migration
        # `a1c8e40f27b9`, which autogenerate cannot faithfully diff.
        UniqueConstraint("tenant_id", "phone_e164"),
        Index(
            "uq_dnc_list_global_phone",
            "phone_e164",
            unique=True,
            postgresql_where=text("tenant_id IS NULL"),
        ),
    )

    tenant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    phone_e164: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    scope: Mapped[str] = mapped_column(String, nullable=False, server_default="tenant")
    source: Mapped[str | None] = mapped_column(Text)
    added_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class PreferenceScrubRun(PKMixin, Base):
    """One national-DND scrub of one campaign's contact list (SEC-COMP §3, DATA-MODEL §9).

    The NATIONAL half of §3's "DNC-scrubbed (national DND + tenant dnc_list) with scrub
    timestamp", and the row that makes the second half of that phrase exist at all.
    `apps/api/compliance/preference_scrub.py` carries the regulatory sources and the
    argument for the shape; the short version is that the customer preference register
    is not obtainable — an access provider's DLT platform scrubs a list you submit and
    returns a reference, a count and a file valid to the end of the day — so the durable
    fact is a RUN, not a row per number.

    **Counts only. No phone number is ever stored here** (hard rule 6), which is not a
    redaction but the shape of the artefact: the provider's own report returns counts
    rather than numbers, and the numbers it did suppress are applied to
    `campaign_contacts.status = 'dnc_blocked'` where the campaign already holds them.
    That also means no retention policy has to reach this table.

    INSERT-only (hard rule 4, `APPEND_ONLY_TABLES`): a scrub is evidence that a list was
    clean at an instant. An UPDATE that moved `scrubbed_at` forward would launder a
    stale scrub into a fresh one — the one statement this row must be unable to make —
    and a DELETE would erase the evidence for calls already placed on it. A correction
    is a new run with the provider's new reference.

    The CHECK constraints mirror migration `a1c8e40f27b9` and the migration is the
    source of truth (DATA-MODEL §10).
    """

    __tablename__ = "preference_scrub_runs"
    __table_args__ = (
        # Idempotency, as a constraint rather than a convention: one provider reference
        # is one scrub, so a retry whose response was lost records nothing new.
        UniqueConstraint("campaign_id", "provider", "scrub_ref", name="one_run_per_reference"),
        # A run that cannot name the platform that produced it, or the reference that
        # platform issued, is not evidence — it is a claim, and the reference is what an
        # operator re-checks on the portal.
        CheckConstraint("length(btrim(provider)) >= 2", name="run_names_its_provider"),
        CheckConstraint("length(btrim(scrub_ref)) >= 3", name="run_names_its_reference"),
        # Counts are counts, and a scrub cannot suppress more numbers than the list held.
        CheckConstraint("submitted_count >= 0", name="submitted_count_is_a_count"),
        CheckConstraint(
            "suppressed_count >= 0 AND suppressed_count <= submitted_count",
            name="suppressed_within_submitted",
        ),
        # The validity window is a fact about the run, stored so a provider's rule
        # change cannot retroactively extend a scrub somebody already dialled on.
        CheckConstraint("expires_at > scrubbed_at", name="run_expires_after_it_ran"),
        # The gate's read: the newest run for one campaign. `scrubbed_at` is the
        # provider's clock, which is the one the window belongs to.
        Index("ix_preference_scrub_runs_campaign", "campaign_id", text("scrubbed_at DESC")),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # SET NULL, the answer `first_campaign_reviews.reviewed_campaign_id` already gives
    # for an evidence pointer, and for the same two reasons. CASCADE would let a DELETE
    # destroy the record of a scrub calls were placed on (and is what
    # `check_ledger_immutability` refuses on an append-only table); RESTRICT would make
    # a scrubbed campaign undeletable forever, i.e. it would decide a product question
    # as a side effect of storing evidence. The pointer is evidence; losing it leaves
    # the run still naming its tenant, provider, reference, counts and instants.
    campaign_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL")
    )
    # WHICH access provider's DLT platform ran it. Free text rather than an enum: the
    # set is "whoever we hold an RTM relationship with", which is a commercial fact that
    # changes without a migration, and a CHECK we had to guess at would refuse the first
    # real answer.
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    # The reference number the platform issued for the run — the handle that makes this
    # row checkable against something outside our database.
    scrub_ref: Mapped[str] = mapped_column(Text, nullable=False)
    # When the PROVIDER ran it, not when we typed it in. `recorded_at` is the second
    # fact, and they differ by however long an operator took.
    scrubbed_at: Mapped[datetime] = mapped_column(nullable=False)
    expires_at: Mapped[datetime] = mapped_column(nullable=False)
    submitted_count: Mapped[int] = mapped_column(Integer, nullable=False)
    suppressed_count: Mapped[int] = mapped_column(Integer, nullable=False)
    # An `admin_users.id`, not a typed name: an auditor asks who, and a string nobody
    # can resolve to a person is not an answer. Nullable so a future worker that calls a
    # provider API can record a run no human performed.
    recorded_by_admin_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT")
    )
    recorded_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class DltRegistration(PKMixin, TimestampMixin, Base):
    """Whether this client may lawfully have calls placed on their behalf (SEC-COMP §3).

    The DLT role model, per §3: the **client is the Principal Entity (PE)** and
    **WHYB Voice is the registered Telemarketer (TM)** linked to them. Three registrations
    exist at the registrar and only two of them had a home in this schema —
    `phone_numbers.dlt_status` (the header) and `dlt_templates.status` (the voice
    template). This is the third and the widest: the ENTITY. A registered header on an
    unregistered entity is still unregistered traffic, dropped at the network as spam,
    with the complaints filed against the client.

    One row per tenant (UNIQUE on tenant_id): a business is one Principal Entity. The
    row is MUTABLE — a registration is suspended and restored over its life — so this
    is deliberately not an append-only ledger; `audit_log` carries who changed it.

    NOT modelled here: WHYB Voice's OWN TM registration, which §3 also names. That is a
    company-level fact, true or false for every tenant at once, and it belongs with the
    other global switches in `platform_state` (DATA-MODEL §9a), not in a per-tenant
    table where it would be stored N times and disagree with itself.
    """

    __tablename__ = "dlt_registrations"
    __table_args__ = (
        UniqueConstraint("tenant_id"),
        CheckConstraint(f"status IN {PE_REGISTRATION_STATUSES!r}", name="status_enum"),
        CheckConstraint(f"tm_link_status IN {TM_LINK_STATUSES!r}", name="tm_link_status_enum"),
        # An `active` registration that cannot name its PE id is not a registration,
        # it is a claim. The id is what an operator checks against the registrar.
        CheckConstraint(
            "status <> 'active' OR (pe_id IS NOT NULL AND registered_at IS NOT NULL)",
            name="active_registration_names_its_pe",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    pe_id: Mapped[str | None] = mapped_column(Text)  # the registrar's Principal Entity id
    entity_name: Mapped[str | None] = mapped_column(Text)  # as registered, not as branded
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="not_started")
    tm_link_status: Mapped[str] = mapped_column(String, nullable=False, server_default="not_linked")
    registered_at: Mapped[datetime | None]
    verified_at: Mapped[datetime | None]  # when WE last checked it against the registrar


class KycRecord(PKMixin, TimestampMixin, Base):
    """Whether we know who this business is, to the standard a telecom connection needs.

    The last R-11 mitigation (BRD §245) and SURFACES §2b's last self-serve bullet:
    "Number purchase + KYC: gated; calling stays disabled until verification clears."

    **Not the same fact as `DltRegistration`, and deliberately not overlapping it.** PE
    registration proves the client may have commercial calls sent under their headers
    and templates, verified by an access provider on a DLT portal. This proves that a
    named person at WHYB Voice checked this business's identity against a named document
    before a *connection* was provisioned for them — the DoT business-connection regime
    (CIN/licence + address + GST + end-user list), which attaches to the number, not to
    the message. The two ask for overlapping documents and are held by different
    parties for different purposes; neither satisfies the other. Sources are in
    `apps/api/compliance/kyc.py`.

    One row per tenant, MUTABLE, absent from `APPEND_ONLY_TABLES` — same reasoning as
    `DltRegistration`: a verification is cleared and later expires, the gate reads the
    current state on every provisioning attempt, and `audit_log` carries who changed it.

    **No identity document is stored here.** `document_ref` is a public business-registry
    identifier and `evidence_ref` is a reference to where the pack is filed. The CHECK
    constraints mirror migration a3f6b1e02d95 and the migration is the source of truth
    (DATA-MODEL §10).
    """

    __tablename__ = "kyc_records"
    __table_args__ = (
        UniqueConstraint("tenant_id"),
        CheckConstraint(f"status IN {KYC_STATUSES!r}", name="status_enum"),
        CheckConstraint(
            f"entity_type IS NULL OR entity_type IN {KYC_ENTITY_TYPES!r}", name="entity_type_enum"
        ),
        CheckConstraint(
            f"document_kind IS NULL OR document_kind IN {KYC_DOCUMENT_KINDS!r}",
            name="document_kind_enum",
        ),
        # "A verified row names whoever verified it" — a human or a licensed provider
        # (D-635, migration `b6e41d9c3a72`). Two arms, each as strict as the single
        # predicate it replaces: the operator arm still demands a document, a reference
        # and an admin; the aggregator arm demands the provider, its reference and the
        # name it attested. Relaxing to "admin may be null" would have deleted the
        # guarantee for the operator path too.
        CheckConstraint(
            "status <> 'verified' OR (verified_at IS NOT NULL AND ("
            "  (verification_source = 'operator'"
            "     AND document_kind IS NOT NULL AND document_ref IS NOT NULL"
            "     AND verified_by_admin_id IS NOT NULL)"
            "  OR"
            "  (verification_source = 'aggregator'"
            "     AND verification_provider IS NOT NULL AND verification_reference IS NOT NULL"
            "     AND verified_name IS NOT NULL)"
            "))",
            name="verified_names_its_evidence",
        ),
        CheckConstraint(
            "verification_source IS NULL OR verification_source IN ('operator', 'aggregator')",
            name="verification_source_enum",
        ),
        CheckConstraint(
            f"verification_provider IS NULL OR verification_provider IN {KYC_PROVIDERS!r}",
            name="verification_provider_enum",
        ),
        CheckConstraint(
            "(verification_provider IS NULL) = (verification_reference IS NULL)",
            name="provider_and_reference_travel",
        ),
        # The question a support person asks. "Rejected, no reason recorded" is the
        # ticket nobody can close.
        CheckConstraint(
            "status <> 'rejected' OR rejection_reason IS NOT NULL",
            name="rejected_names_its_reason",
        ),
        # Backstop, not the control: no permitted registry identifier is twelve bare
        # digits, so a value shaped like an Aadhaar is someone pasting personal data
        # into a business field, refused at the moment of the mistake.
        CheckConstraint(
            "document_ref IS NULL OR document_ref !~ '^[0-9]{12}$'",
            name="document_ref_is_not_an_aadhaar",
        ),
        # And on the two an OPERATOR types. `/legal/privacy` §4 lists the signatory's name
        # and the evidence reference among the fields it promises refuse a twelve-digit
        # bare number; they were the two the promise covered and the schema did not.
        CheckConstraint(
            "signatory_name IS NULL OR signatory_name !~ '^[0-9]{12}$'",
            name="signatory_name_is_not_an_aadhaar",
        ),
        CheckConstraint(
            "evidence_ref IS NULL OR evidence_ref !~ '^[0-9]{12}$'",
            name="evidence_ref_is_not_an_aadhaar",
        ),
        # The same backstop on the two columns an aggregator result writes. A NAME column
        # is where a careless paste lands.
        CheckConstraint(
            "verification_reference IS NULL OR verification_reference !~ '^[0-9]{12}$'",
            name="verification_reference_is_not_an_aadhaar",
        ),
        CheckConstraint(
            "verified_name IS NULL OR verified_name !~ '^[0-9]{12}$'",
            name="verified_name_is_not_an_aadhaar",
        ),
        # D-696 (migration c5e9a2d71b48). The PAN check names its reviewer and instant.
        CheckConstraint(
            "owner_pan_checked = (owner_pan_checked_at IS NOT NULL) "
            "AND owner_pan_checked = (owner_pan_checked_by_admin_id IS NOT NULL)",
            name="owner_pan_check_names_who_and_when",
        ),
        # The manual path takes a PAN card only: no Aadhaar submission may wait for a
        # reviewer (Aadhaar regs 2021, reg. 16C(1)). A decided one stays as it was.
        CheckConstraint(
            "NOT (kyc_path = 'manual' AND owner_id_type = 'aadhaar' "
            "AND status IN ('submitted', 'in_review'))",
            name="no_manual_aadhaar_awaits_review",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="not_started")
    entity_type: Mapped[str | None] = mapped_column(Text)
    document_kind: Mapped[str | None] = mapped_column(Text)
    # The public registry identifier — CIN/LLPIN/GSTIN/Udyam. Never a scan, never a
    # natural person's document number.
    document_ref: Mapped[str | None] = mapped_column(Text)
    # Who signed for the entity. A name, so support knows whom to call back; their
    # identity document stays with the licensee's CAF and never lands here.
    signatory_name: Mapped[str | None] = mapped_column(Text)
    # WHERE the verification pack is filed (ticket id / object key). A reference, on the
    # same principle as `outbound_webhooks.secret_ref`: the pointer travels, the
    # document does not.
    evidence_ref: Mapped[str | None] = mapped_column(Text)
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    # BY WHOM. An `admin_users.id`, not a free-text name: an auditor asks who, and a
    # string nobody can resolve to a person is not an answer.
    verified_by_admin_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT")
    )
    submitted_at: Mapped[datetime | None]
    verified_at: Mapped[datetime | None]
    # WHO verified (D-635): `operator` or `aggregator`. The discriminant of the evidence
    # constraint above, so a row that cannot say can never be `verified`.
    verification_source: Mapped[str | None] = mapped_column(Text)
    verification_provider: Mapped[str | None] = mapped_column(Text)
    # The aggregator's own transaction id. The liability artefact — a licensed third
    # party can be asked to corroborate it — and no identity document is derivable
    # from it.
    verification_reference: Mapped[str | None] = mapped_column(Text)
    # The holder name the aggregator attested. A NAME, deliberately without the number
    # it was read from, exactly as `signatory_name` is.
    verified_name: Mapped[str | None] = mapped_column(Text)
    # D-692 (migration a7c3e91d5f20). Which path the client chose, and the business facts
    # a numbering application needs whichever path it was.
    kyc_path: Mapped[str | None] = mapped_column(Text)
    legal_business_name: Mapped[str | None] = mapped_column(Text)
    gst_registered: Mapped[bool | None]
    gstin: Mapped[str | None] = mapped_column(Text)
    # The admin override: DigiLocker required even after a manual review passed. Outbound
    # stays blocked until `digilocker_verified_at` is later than `digilocker_required_at`.
    digilocker_required: Mapped[bool] = mapped_column(server_default=text("false"))
    digilocker_required_reason: Mapped[str | None] = mapped_column(Text)
    digilocker_required_at: Mapped[datetime | None]
    digilocker_required_by_admin_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT")
    )
    digilocker_verified_at: Mapped[datetime | None]
    # Whether `verified_name` matches `signatory_name`; NULL until a DigiLocker run lands.
    name_match: Mapped[bool | None]
    # Which owner ID was used (`aadhaar` | `pan`) and that ID MASKED — never a full number;
    # the migration's CHECK pins the two masked shapes exactly. The manual path writes `pan`
    # only (D-696); `aadhaar` comes from DigiLocker or a review decided before D-696.
    owner_id_type: Mapped[str | None] = mapped_column(Text)
    owner_id_masked: Mapped[str | None] = mapped_column(Text)
    # D-696: the reviewer matched the PAN, name and date of birth at the Income Tax "Verify
    # Your PAN" service before approving. The date of birth is never stored.
    owner_pan_checked: Mapped[bool] = mapped_column(server_default=text("false"))
    owner_pan_checked_at: Mapped[datetime | None]
    owner_pan_checked_by_admin_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT")
    )


class KycDocument(PKMixin, TimestampMixin, Base):
    """One uploaded KYC file's metadata (D-692; migration a7c3e91d5f20).

    The bytes are in object storage under `kyc-documents/{tenant}/`. One CURRENT row per
    `(tenant, slot)`; a replacement stamps `superseded_at` on the old row, so the file an
    admin reviewed stays identifiable after the client uploads another.

    `delete_requested_at` is set when the file is due to go (an owner ID once its review is
    decided, a superseded upload) and `purged_at` only after the object delete succeeded,
    so a failed delete is a row the nightly purge retries (`workers/kyc_owner_id_purge`,
    migration b4d8e1f3a6c9) rather than one reading "deleted" over a file still held. The
    row stays as the record that the file existed.
    """

    __tablename__ = "kyc_documents"
    __table_args__ = (
        CheckConstraint(
            "(slot IN ('business', 'business_second') "
            "AND kind IN ('gst', 'incorporation', 'udyam')) OR "
            "(slot = 'owner_id' AND kind IN ('aadhaar', 'pan_card'))",
            name="slot_and_kind",
        ),
        # D-696: `aadhaar` survives only on rows from before the manual path stopped taking
        # it, and every such file is on its way out.
        CheckConstraint(
            "kind <> 'aadhaar' OR delete_requested_at IS NOT NULL",
            name="aadhaar_copy_never_held",
        ),
        CheckConstraint(
            "content_type IN ('application/pdf', 'image/jpeg', 'image/png')",
            name="content_type_enum",
        ),
        CheckConstraint("size_bytes > 0 AND size_bytes <= 5242880", name="size_bounded"),
        CheckConstraint("char_length(filename) BETWEEN 1 AND 99", name="filename_bounded"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_hex"),
        CheckConstraint(
            "purged_at IS NULL OR delete_requested_at IS NOT NULL", name="purged_after_requested"
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    slot: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    uploaded_by_user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    # The envelope the object's ciphertext was sealed under (`core/envelope.seal_bytes`).
    payload_nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    dek_wrapped: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    dek_nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    kek_version: Mapped[int] = mapped_column(Integer, nullable=False)
    superseded_at: Mapped[datetime | None]
    delete_requested_at: Mapped[datetime | None]
    purged_at: Mapped[datetime | None]
    #: Failed purge attempts and the last one. The purge tries rows that have not failed
    #: first, so a file whose delete keeps failing cannot hold its bounded batch.
    purge_failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    purge_failed_at: Mapped[datetime | None]


class OutboundPledgeAcceptance(PKMixin, Base):
    """A client's acceptance of one version of the no-cold-calls pledge (D-692).

    APPEND-ONLY (`APPEND_ONLY_TABLES`): re-accepting is a new row. The gate reads the
    latest row's `pledge_version` against `compliance.outbound_pledge.PLEDGE_VERSION`.
    """

    __tablename__ = "outbound_pledge_acceptances"
    __table_args__ = (
        CheckConstraint("pledge_version > 0", name="version_positive"),
        CheckConstraint("text_sha256 ~ '^[0-9a-f]{64}$'", name="text_sha256_hex"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    pledge_version: Mapped[int] = mapped_column(Integer, nullable=False)
    text_sha256: Mapped[str] = mapped_column(Text, nullable=False)
    accepted_by_user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    ip: Mapped[str | None] = mapped_column(Text)
    accepted_at: Mapped[datetime] = mapped_column(server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class KycVerificationRequest(PKMixin, TimestampMixin, Base):
    """One client-initiated verification run (D-635; migration `b6e41d9c3a72`).

    It exists so the unauthenticated webhook can learn WHOSE outcome it is holding
    without trusting the payload: `(provider, provider_ref)` is unique, and it was
    written by us before the client could reach the provider. That uniqueness is also
    the idempotency key — a redelivery finds a run already terminal — which is why
    there is no `webhook_inbox_events` claim beside it.

    Separate from `KycRecord` because a tenant may attempt verification many times
    (abandoned, expired, refused at the provider) while holding exactly one RESULT.
    Squeezing attempts into the one-row-per-tenant record would lose every attempt but
    the last, including the failed ones, which are the interesting ones.
    """

    __tablename__ = "kyc_verification_requests"
    __table_args__ = (
        UniqueConstraint("provider", "provider_ref"),
        CheckConstraint(
            "status IN ('created', 'completed', 'failed', 'expired')", name="status_enum"
        ),
        CheckConstraint(f"provider IN {KYC_PROVIDERS!r}", name="provider_enum"),
        CheckConstraint(f"entity_type IN {KYC_ENTITY_TYPES!r}", name="entity_type_enum"),
        CheckConstraint(
            "status <> 'failed' OR failure_reason IS NOT NULL", name="failed_names_its_reason"
        ),
        CheckConstraint("provider_ref !~ '^[0-9]{12}$'", name="provider_ref_is_not_an_aadhaar"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    provider_ref: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="created")
    # WHICH branch. A sole proprietor IS the entity; every other type verifies the
    # authorised signatory and still needs an operator to check the registry entry.
    entity_type: Mapped[str] = mapped_column(Text, nullable=False)
    # Our word for why it failed, never the vendor's raw payload — it is rendered to a
    # client.
    failure_reason: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None]
    # Which DigiLocker record the client chose to share (D-692); NULL on older runs.
    id_document: Mapped[str | None] = mapped_column(Text)


class CarrierComplianceApplication(PKMixin, TimestampMixin, Base):
    """A tenant's compliance application with our former telephony carrier (migration
    c7a4f9e15b03). No longer written or read by any gate; kept with its rows, and the
    document objects they name, until the table is dropped (hard rule 8). The CHECKs mirror
    the migration, which is the source of truth (DATA-MODEL §10).
    """

    __tablename__ = "carrier_compliance_applications"
    __table_args__ = (
        UniqueConstraint("tenant_id", "carrier"),
        CheckConstraint(f"status IN {CARRIER_APPLICATION_STATUSES!r}", name="status_enum"),
        CheckConstraint(f"carrier IN {CARRIER_APPLICATION_CARRIERS!r}", name="carrier_enum"),
        CheckConstraint(
            f"document_kind IS NULL OR document_kind IN {CARRIER_APPLICATION_DOCUMENT_KINDS!r}",
            name="document_kind_enum",
        ),
        # An application that has been SENT names what was sent, and when. A `submitted`
        # row with no document reference is a state nobody can act on in either direction.
        CheckConstraint(
            "status NOT IN ('submitted', 'accepted', 'rejected', 'expired') OR "
            "(document_kind IS NOT NULL AND document_object_ref IS NOT NULL "
            "AND submitted_at IS NOT NULL)",
            name="submitted_names_its_documents",
        ),
        # Acceptance without the carrier's id is a green light attached to nothing: that
        # id is what a number purchase has to quote.
        CheckConstraint(
            "status <> 'accepted' OR (carrier_application_id IS NOT NULL "
            "AND decided_at IS NOT NULL)",
            name="accepted_names_the_carriers_id",
        ),
        CheckConstraint(
            "status <> 'rejected' OR (rejection_reason IS NOT NULL AND decided_at IS NOT NULL)",
            name="rejected_names_its_reason",
        ),
        # A decision is a fact a person at WHYB Voice relayed from the carrier. One nobody
        # signed is not evidence — `FirstCampaignReview` makes the same demand.
        CheckConstraint(
            "status NOT IN ('accepted', 'rejected') OR recorded_by_admin_id IS NOT NULL",
            name="decided_names_its_operator",
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    carrier: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="not_started")
    # THEIRS. Carried, never interpreted, and quoted back at purchase time.
    carrier_application_id: Mapped[str | None] = mapped_column(Text)
    document_kind: Mapped[str | None] = mapped_column(Text)
    # Object-store keys, never bytes. The key names the tenant and this row, so an
    # account offboarding can enumerate every object of one application by prefix.
    document_object_ref: Mapped[str | None] = mapped_column(Text)
    # What the client called the file. Shown back to them so they can tell which document
    # is on file; sanitised at the door and never part of an object key.
    document_filename: Mapped[str | None] = mapped_column(Text)
    # The application form signed by the authorised signatory, carrying the company seal.
    signed_application_ref: Mapped[str | None] = mapped_column(Text)
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    # WHO at WHYB Voice relayed the carrier's decision. An `admin_users.id`, not a name:
    # an auditor asks who, and a string nobody can resolve to a person is not an answer.
    recorded_by_admin_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT")
    )
    submitted_at: Mapped[datetime | None]
    decided_at: Mapped[datetime | None]


class FirstCampaignReview(PKMixin, TimestampMixin, Base):
    """RETIRED (D-783): the first-campaign manual review, which no code reads or writes.

    D-51 held a self-serve account's campaigns until a human at WHYB Voice released it.
    The founder removed the review on 15 Oct 2026 (ROADMAP D-783). The table, its rows and
    its RLS stay for one release (hard rule 8: never drop in the release that stops
    writing); a later release's migration drops it along with this model, its registry
    entries and the `live/topics.QUIET_TABLES` row.

    One row per tenant, MUTABLE, absent from `APPEND_ONLY_TABLES`; the decisions it held
    are also in `audit_log` (`first_campaign_review.decided`).

    The CHECK constraints mirror migration c4d9e18a72b6 and the migration is the source
    of truth (DATA-MODEL §10).
    """

    __tablename__ = "first_campaign_reviews"
    __table_args__ = (
        UniqueConstraint("tenant_id"),
        CheckConstraint(f"status IN {FIRST_CAMPAIGN_REVIEW_STATUSES!r}", name="status_enum"),
        CheckConstraint(
            f"decision_source IN {FIRST_CAMPAIGN_DECISION_SOURCES!r}",
            name="decision_source_enum",
        ),
        # WHO, as a constraint: an operator release that cannot name its operator is not
        # a review. The only exempt rows say in the same breath that no operator made
        # them (`migration_backfill`).
        CheckConstraint(
            "decision_source <> 'operator' OR decided_by_admin_id IS NOT NULL",
            name="operator_decision_names_its_operator",
        ),
        # WHAT was reviewed. A release nobody can account for later is the audit finding
        # this table exists to avoid.
        CheckConstraint(
            "length(btrim(decision_note)) >= 3", name="decision_says_what_was_reviewed"
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String, nullable=False)
    # EVIDENCE, never the mechanism: which campaign the operator actually read. SET NULL
    # on delete, because losing the pointer must not change whether the account is
    # cleared — a hold that a DELETE could clear is not a hold.
    reviewed_campaign_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL")
    )
    decision_note: Mapped[str] = mapped_column(Text, nullable=False)
    decision_source: Mapped[str] = mapped_column(String, nullable=False, server_default="operator")
    # An `admin_users.id`, not a typed name: an auditor asks who, and a string nobody can
    # resolve to a person is not an answer.
    decided_by_admin_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT")
    )
    decided_at: Mapped[datetime] = mapped_column(nullable=False)


#: The reasons a tenant can be on the retention worklist. Closed, and rendered verbatim
#: into `ck_retention_worklist_reason_enum` — a new reason needs a new writer, which needs
#: a migration anyway, so a closed vocabulary costs nothing and keeps the table
#: self-describing. `kb_source` is the only one today; `_due_tenants` explains why it is
#: the only artefact a tenant can hold without ever publishing an agent.
RETENTION_WORKLIST_REASONS = (
    "kb_source",
    # A tenant can hold copilot memories with no published agent — an owner mid-onboarding
    # asking the assistant about the screen they are filling in is the ordinary case, not
    # the corner — so `engine_agent_routes` cannot name them. Same hole, same answer
    # (migration d4a9c17e6b02, an AFTER INSERT trigger on `copilot_memories`).
    #
    # It is ALSO what lets the distillation cron find work at all: `copilot_memories` is
    # FORCE-RLS'd, so an untenanted session sees zero rows of it, and this table hands an
    # untenanted reader tenant IDS and nothing else — which is exactly the cost
    # `retention._due_tenants` refused to pay by exempting a content table instead.
    "copilot_memory",
)


class RetentionWorklistEntry(Base):
    """A tenant the retention sweep MUST reach that the engine bridge cannot name (D-368).

    THE HOLE THIS CLOSES. `retention._due_tenants` derives the nightly sweep's worklist
    from `engine_agent_routes`, which is exact for anything involving a CALL — a call row
    only ever exists for a published agent. D-179 then made KNOWLEDGE expirable, and a
    knowledge source is the one expirable artefact a tenant can hold without ever
    publishing anything: upload a document, have an operator reject it, and the tenant has
    a `kb_sources` row that `_KB_EXPIRABLE` matches, a `kb` retention policy at 365 days,
    and no `engine_agent_routes` row. Its nightly sweep never ran. Retention is a DPDP
    obligation, so a tenant silently outside it is a compliance failure, not a backlog
    item.

    WHY A TABLE RATHER THAN READING `kb_sources` ACROSS TENANTS. The sweep needs one fact
    — "this tenant holds something expirable" — and reading it off `kb_sources` means an
    RLS exemption on a table holding CLIENT CONTENT (titles, and the documents behind
    them). This table is the fact and nothing else: a tenant id, a reason from a closed
    vocabulary, and when it was first seen.

    AND IT IS NOT AN RLS EXEMPTION EITHER, which is the part worth reading twice. Its
    `tenant_isolation` policy is the strict own-tenant form for every verb, and a second
    `FOR SELECT` policy widens reads to sessions with NO tenant GUC — the retention
    worker, and nothing else. Both consult the GUC, so `check_rls_coverage` judges this by
    the ordinary rule and it belongs in `db/registry.TENANT_TABLES` beside every other
    tenant table. `engine_agent_routes` is the near neighbour and is deliberately not the
    model: its `FOR SELECT USING (true)` is readable cross-tenant from a CLIENT session
    too, which this problem never needed.

    WHY A DATABASE TRIGGER WRITES IT, and not `kb/service.py`. D-368's own objection to a
    second bridge was that it would be "a second bridge to keep in step with the first".
    A trigger on `kb_sources` removes the keeping-in-step: the invariant holds for every
    writer of that table, including ones nobody has written yet and an operator inserting
    by hand at 3am. This repo already enforces its other legal-grade invariant — hard rule
    4's append-only ledgers — in the database rather than in a code path, for the same
    reason. Migration `b2e6f10c94d7` carries the trigger, the backfill for tenants already
    in the hole, and the RLS policies.

    NOT append-only and not versioned: it is an index, not a record. `ON CONFLICT DO
    NOTHING` on the natural key means a tenant that uploads a hundred documents has one
    row, and `registered_at` answers "since when" for an auditor asking how long a tenant
    has been inside the sweep's reach.
    """

    __tablename__ = "retention_worklist"
    __table_args__ = (
        CheckConstraint(
            f"reason IN {RETENTION_WORKLIST_REASONS!r}", name="retention_worklist_reason_enum"
        ),
    )

    # Composite PK: (tenant, reason) IS the natural key. Keyed on the pair rather than on
    # the tenant alone so a future second writer records its own reason instead of
    # colliding with — or silently overwriting — the first one's.
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), primary_key=True
    )
    reason: Mapped[str] = mapped_column(String, primary_key=True)
    registered_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class RetentionPolicy(PKMixin, Base):
    __tablename__ = "retention_policies"
    __table_args__ = (
        CheckConstraint(f"data_category IN {DATA_CATEGORIES!r}", name="category_enum"),
        CheckConstraint(f"action IN {RETENTION_ACTIONS!r}", name="action_enum"),
        # TRAI 90-day floor for recordings (SEC-COMP §1)
        CheckConstraint(
            "data_category != 'recording' OR ttl_days >= 90", name="recording_ttl_floor"
        ),
        # A TTL is a DURATION, and zero or negative is not one. Without this a policy row
        # saying `ttl_days = 0` makes every row of that category expired the instant it
        # is written — the sweep would empty a live client's CRM on the next tick and the
        # only thing standing between them and that is that nothing writes these rows
        # today except onboarding. "Nothing writes it yet" is not a constraint; this is
        # (migration 9c1d3e7a05f4).
        CheckConstraint("ttl_days > 0", name="ttl_positive"),
        # ONE policy per category per tenant. Two rows for the same category is not a
        # harmless duplicate: `sweep_tenant` loops the probe's rows and applies each, so
        # the shorter TTL silently wins over the one the client agreed to, and a screen
        # that renders "your retention settings" has to pick one to show. The DB now
        # refuses the ambiguity instead of leaving each reader to resolve it differently.
        UniqueConstraint("tenant_id", "data_category", name="one_policy_per_category"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    data_category: Mapped[str] = mapped_column(String, nullable=False)
    ttl_days: Mapped[int] = mapped_column(Integer, nullable=False)
    action: Mapped[str] = mapped_column(String, nullable=False, server_default="delete")
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class RecordingErasureHold(PKMixin, Base):
    """One call recording whose ERASURE IS OWED AND NOT YET LAWFUL — and the date it is.

    WHY THIS TABLE EXISTS AT ALL. A DPDP erasure clears `calls.recording_url` at any age
    (SEC-COMP §4 reserves the decision to destroy under-floor audio EARLY to the
    founder). Clearing the pointer used to be the whole of it, and that had a
    consequence nobody wrote down: the key was the only handle anything had on the
    object, so after the erasure no query could name the bytes. The retention sweep's
    recording arm selects `WHERE recording_url IS NOT NULL`, so it could never reach
    them either. **An erasure request therefore made the audio permanently
    undeletable** — the one outcome neither reading of the DPDP/TRAI tension wants. This
    row is the handle that survives the pointer clear.

    THE LEGAL SHAPE IT ENCODES. DPDP §12(3) requires erasure "unless retention of the
    same is necessary for the specified purpose or for compliance with any law for the
    time being in force". A retention obligation is therefore a reason to DEFER an
    erasure, not to refuse it: when the obligation lapses the duty revives, and DPDP
    §8(7)'s storage limitation makes keeping the data past that point its own breach. So
    a recording inside the retention floor is not "kept"; it is scheduled. `erase_after`
    is the earliest instant at which destroying it is lawful, and the sweep destroys it
    then without anyone filing a second request.

    NOT a ledger, deliberately: `erased_at` is stamped when the bytes go, so this is a
    worklist with a completion mark and it must never join
    `db/registry.APPEND_ONLY_TABLES`. What is append-only about an erasure is the PROOF
    (`deletion_requests.proof`), and that is a different table.

    `object_key` is not personal data — `recordings/{tenant}/{yyyy}/{mm}/{call}.wav`
    names a call, not a person — but the ROW is tenant data and is RLS'd like every
    other (hard rule 1). The unique constraint is what makes a retried erasure idempotent
    in the database rather than by convention.
    """

    __tablename__ = "recording_erasure_holds"
    __table_args__ = (
        UniqueConstraint("tenant_id", "object_key", name="one_hold_per_object"),
        CheckConstraint(
            "num_nonnulls(request_id, tenant_erasure_id) = 1", name="one_owning_erasure"
        ),
        # The sweep's only query: this tenant's holds that are due and not yet done.
        Index(
            "ix_recording_erasure_holds_due",
            "tenant_id",
            "erase_after",
            postgresql_where=text("erased_at IS NULL"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # The call survives an erasure as a stripped, countable shell, so this FK is stable.
    call_id: Mapped[UUID] = mapped_column(
        ForeignKey("calls.id", ondelete="RESTRICT"), nullable=False
    )
    # WHICH erasure incurred the obligation, so the destruction can be tied back to the
    # certificate that promised it. EXACTLY ONE of the two is set, and the database says
    # so (`ck_recording_hold_one_owner`, migration f3a71c9e26b4): there are two kinds of
    # erasure — one data principal's DPDP §12 request, and the end of a whole engagement
    # — and both must be able to schedule a destruction they may not perform yet. Two
    # exclusive FKs rather than one column with two meanings, because a certificate has
    # to be nameable from the row.
    request_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("deletion_requests.id", ondelete="RESTRICT")
    )
    tenant_erasure_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("tenant_erasure_requests.id", ondelete="RESTRICT")
    )
    object_key: Mapped[str] = mapped_column(Text, nullable=False)
    erase_after: Mapped[datetime] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    erased_at: Mapped[datetime | None]


class DeletionRequest(PKMixin, Base):
    """Deletion-with-proof (DPDP): proof JSON records what/where/when/hashes.

    The number lives exactly as long as the erasure takes. An OPEN request carries it
    because the worker's only handle on the subject is this row; a COMPLETED request has
    it cleared in the same UPDATE that stamps `proof`, because otherwise the record
    proving we erased someone is the last surviving copy of their number and no retention
    policy covers this table (migration f4a8e1c07b62). `subject_ref` — the same
    sha256(number)[:32] as the proof's `subject_hash` and the subject-access export — is
    what answers "have we already erased this person?" afterwards, and it answers it only
    to a reader who already holds the number.

    Two constraints keep those halves honest and are declared here to match the
    migration: an open request must name its subject, and every row must carry its
    reference. The first is also what keeps the partial unique index below total over the
    rows it covers — a NULL never conflicts in a unique index, so a request that could
    lose its number while still open would silently opt out of the one-open-request
    guarantee.

    `subject_ref` is NOT NULL and a BEFORE INSERT trigger derives it from the number when
    a writer does not supply one, so the hash cannot drift from the number and no INSERT
    written before the column existed becomes a failure. The application still writes it
    explicitly; the trigger fills, and never overwrites.
    """

    __tablename__ = "deletion_requests"
    __table_args__ = (
        CheckConstraint(
            "completed_at IS NOT NULL OR phone_e164 IS NOT NULL",
            name="open_request_names_its_subject",
        ),
        CheckConstraint("subject_ref IS NOT NULL", name="subject_ref_not_null"),
        # At most ONE queued, unexecuted erasure per subject (migration e2c47b90d5a1).
        # Partial on purpose: erasure is not terminal for a phone number — the same
        # person can call the same client next month and exercise DPDP §12 again.
        # Declared with a predicate, so autogenerate cannot diff it; the migration is the
        # source of truth for its existence.
        Index(
            "uq_deletion_requests_open_subject",
            "tenant_id",
            "phone_e164",
            unique=True,
            postgresql_where=text("completed_at IS NULL"),
        ),
        Index("ix_deletion_requests_tenant_subject", "tenant_id", "subject_ref"),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # Nullable ONLY after completion — see the CHECK above.
    phone_e164: Mapped[str | None] = mapped_column(Text)
    subject_ref: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str | None] = mapped_column(Text)
    requested_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None]
    proof: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class TenantErasureRequest(PKMixin, Base):
    """The END OF AN ENGAGEMENT, executed and certified (FLOWS §9).

    The writer `organizations.deleted_at` never had. Nine places read that column —
    `core/auth.py` twice, the dial gate, `tenant_exists`, `assert_account_open`, the
    admin directory, the health board, `quality/service.py` and the QA sampler — and
    until this table nothing in `apps/` set it (D-120). See
    `apps/api/compliance/tenant_erasure.py` for the state model, and why this is NOT a
    `deletion_requests` row: that table is ONE data principal's DPDP §12 right, keyed by
    a phone number, surfaced in the client realm. This is the client organisation's
    instruction, covering every subject at once, filed and read in the admin realm.

    NOT append-only, and must never join `db/registry.APPEND_ONLY_TABLES`: `completed_at`
    and `proof` are stamped when the worker finishes, exactly as on `deletion_requests`.
    What is append-only about an erasure is the proof document, which is written once.

    The partial unique index is `uq_deletion_requests_open_subject`'s shape and exists
    for the same reason — at most one queued, unexecuted erasure per tenant, so a
    double-click cannot mint two certificates for one act. Declared with a predicate, so
    autogenerate cannot diff it; the migration is the source of truth for its existence.
    """

    __tablename__ = "tenant_erasure_requests"
    __table_args__ = (
        Index(
            "uq_tenant_erasure_requests_open",
            "tenant_id",
            unique=True,
            postgresql_where=text("completed_at IS NULL"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    # Why this client's data was destroyed, verbatim from the operator.
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    requested_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None]
    proof: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class AuditLogEntry(PKMixin, Base):
    """NOT tenant-RLS'd: admin-realm surface reads it cross-tenant, always audited
    itself. INSERT-only. Includes recording/raw-transcript reads (hard rule 5)."""

    __tablename__ = "audit_log"
    __table_args__ = (
        CheckConstraint(f"actor_type IN {ACTOR_TYPES!r}", name="actor_enum"),
        # The CHAIN ORDER, indexed. `(at, id)` is the total order every hash link is
        # computed in, so both chain operations are index-only walks over it: the head
        # read on the write path (`ORDER BY at DESC, id DESC LIMIT 1`, a backward
        # descent to the rightmost leaf) and `verify_chain`'s keyset pages
        # (`WHERE (at, id) > (...) ORDER BY at ASC, id ASC`, which needs the ASC
        # declaration for the row comparison to be an index qual rather than a filter).
        # Declared ASC for that reason; a LIMIT 1 costs the same in either direction.
        Index("ix_audit_log_chain", "at", "id"),
        # "Everything that happened inside view-as session G". PARTIAL, and declared with
        # its predicate so autogenerate cannot diff it (the migration `d7a4c2e91b83` is the
        # source of truth for its existence): almost every row is NULL, and an index that
        # carried them would be paid for on the hottest INSERT path in this module.
        Index(
            "ix_audit_log_via_grant",
            "via_grant_id",
            postgresql_where=text("via_grant_id IS NOT NULL"),
        ),
    )

    actor_type: Mapped[str] = mapped_column(String, nullable=False)
    actor_id: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    tenant_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    action: Mapped[str] = mapped_column(Text, nullable=False)
    object_type: Mapped[str | None] = mapped_column(Text)
    object_id: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(Text)
    #: The view-as grant this act came through, or NULL (D-587, supersedes D-22).
    #:
    #: NOT an FK: grants are signed tokens with no table (`core/impersonation.py` argues
    #: why there is none), so this is the `jti` and it joins to the
    #: `admin.impersonation_started` row that carries the same id in its log summary. With
    #: `actor_id` (the operator) and `tenant_id` (the client) it is the third field of
    #: "admin A, acting as tenant B, in session G" — the sentence D-22 kept true by
    #: refusing the write and D-587 keeps true by recording it.
    #:
    #: IN THE HASH when present, absent from it when NULL, so every row written before this
    #: column existed still verifies under the payload shape it was signed with
    #: (`compliance/audit.py::write_audit`).
    via_grant_id: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    # Tamper-evident chain (BACKEND-PATTERNS §7)
    prev_hash: Mapped[str | None] = mapped_column(Text)
    entry_hash: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class ProcessorErasureTask(PKMixin, Base):
    """One vendor-side erasure obligation this system cannot discharge itself (D-433).

    An erasure deletes our Postgres rows and our object-storage bytes. The voice platform
    that carried the calls keeps its own copy of the recording and the transcript, and
    `docs/evidence/subprocessor-erasure-reach.md` §1 enumerates every `DELETE` route that
    platform documents: none is granular to one data principal. So the obligation is
    discharged by a person writing to the vendor, and this row is what makes that person's
    work visible, overdue-able and answerable.

    The behaviour lives in `compliance/processor_erasure.py`; this is the shape. Two
    columns carry the design and are worth reading before changing anything:

    `subject_ref` is the certificate's own sha256(number)[:32] and never the number. It is
    nullable ONLY for a tenant erasure, which has no single subject — the CHECK in the
    migration enforces that pairing rather than leaving it to a writer.

    `vendor_refs` holds opaque vendor identifiers ONLY — the execution and agent ids the
    vendor itself minted, which are what a support desk needs quoted back. Two database
    CHECKs bound it (hard rule 6): every element must be id-shaped, and no element may be
    entirely digits. The second exists because a bare number passes the first, and it is
    written as "entirely digits" rather than "contains a digit run" because a uuid carries
    a 7-digit run by chance — `b7140255-af33-...` did, on the first test row.
    """

    __tablename__ = "processor_erasure_tasks"
    __table_args__ = (
        CheckConstraint("request_kind IN ('subject', 'tenant')", name="request_kind_is_known"),
        CheckConstraint(
            "processor IN ('voice_engine', 'voice_engine_manual', 'speech', 'llm', 'telephony')",
            name="processor_is_known",
        ),
        CheckConstraint(
            "status IN ('open', 'requested', 'confirmed', 'refused')", name="status_is_known"
        ),
        CheckConstraint(
            "(request_kind = 'tenant') OR (subject_ref IS NOT NULL)",
            name="a_subject_task_names_its_subject",
        ),
        CheckConstraint(
            "emailed_at IS NULL OR email_claimed_at IS NOT NULL", name="emailed_after_claim"
        ),
        # Declared with a predicate so autogenerate cannot diff it; the migration is the
        # source of truth for its existence.
        Index(
            "ix_processor_erasure_open",
            "tenant_id",
            "opened_at",
            postgresql_where=text("status IN ('open', 'requested')"),
        ),
        Index("uq_processor_erasure_request_processor", "request_ref", "processor", unique=True),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    request_ref: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    request_kind: Mapped[str] = mapped_column(Text, nullable=False)
    processor: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'"))
    subject_ref: Mapped[str | None] = mapped_column(Text)
    vendor_refs: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )
    vendor_reference: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    opened_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    requested_at: Mapped[datetime | None] = mapped_column()
    answered_at: Mapped[datetime | None] = mapped_column()
    #: The erasure job's written request to the platform (`workers/engine_erasure_requests`):
    #: claimed before the send, stamped after it, to the platform's support address.
    email_claimed_at: Mapped[datetime | None] = mapped_column()
    emailed_at: Mapped[datetime | None] = mapped_column()
    emailed_to: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now(), nullable=False
    )


#: The two states a declaration can be in (`compliance/autodialer.py`); the CHECK in
#: migration `e5c1a70b93f4` spells it.
NOTICE_STATES = ("notified", "withdrawn")


class AutodialerNotice(PKMixin, Base):
    """A client's declaration of the numbers its automated calls come from (D-941).

    Written by `compliance/autodialer.record_declaration` and read by the dial gate. Rows
    from D-637's notice (before D-762) name a provider and an objective and carry no
    attestation; rows since D-941 carry the attestation and may leave those two empty.

    INSERT-only (hard rule 4). A withdrawal is a NEW row with `state='withdrawn'`, and the
    current position is the LATEST row for the tenant: an UPDATE would destroy the evidence
    of what was declared while earlier calls were placed. The append-only and no-truncate
    triggers enforce that at the database.

    The constraints below mirror migrations `e5c1a70b93f4` and `d941a2c7e5b3`, which are
    the source of truth (DATA-MODEL §10).
    """

    __tablename__ = "autodialer_notices"
    __table_args__ = (
        CheckConstraint(f"state IN {NOTICE_STATES!r}", name="state_enum"),
        CheckConstraint("length(btrim(access_provider)) > 0", name="access_provider_present"),
        CheckConstraint("length(btrim(objective)) > 0", name="objective_present"),
        CheckConstraint(
            "(attestation_version IS NULL) = (attestation_sha256 IS NULL)",
            name="attestation_paired",
        ),
        CheckConstraint(
            "attestation_sha256 IS NULL OR attestation_sha256 ~ '^[0-9a-f]{64}$'",
            name="attestation_sha256_hex",
        ),
        CheckConstraint(
            "attestation_sha256 IS NOT NULL "
            "OR (access_provider IS NOT NULL AND objective IS NOT NULL)",
            name="attested_or_described",
        ),
        Index("ix_autodialer_notices_latest_for_tenant", "tenant_id", text("created_at DESC")),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    state: Mapped[str] = mapped_column(String, nullable=False)
    # D-637 rows only: the client's own carrier relationship, which we may never see.
    access_provider: Mapped[str | None] = mapped_column(Text)
    objective: Mapped[str | None] = mapped_column(Text)
    #: The attestation accepted (`autodialer.DECLARATION_VERSION`) and the SHA-256 of its
    #: exact text; NULL on D-637 rows, which therefore cover no dial.
    attestation_version: Mapped[int | None] = mapped_column(SmallInteger)
    attestation_sha256: Mapped[str | None] = mapped_column(Text)
    # A DATE: what a letter is dated, in the client's own calendar. An instant would
    # invite a timezone question the evidence cannot answer.
    notified_on: Mapped[date] = mapped_column(Date, nullable=False)
    notice_reference: Mapped[str | None] = mapped_column(Text)
    # The numbers the calls will present, in E.164 (migration `f39583a282fb`).
    declared_clis: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    recorded_by: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class A2pNumberFiling(PKMixin, Base):
    """WHYB Voice's filing of a client's authorised calling numbers with the telephone
    company (D-941, as amended 30 Oct 2026). Written by `compliance/a2p_filing.record_filing`.

    A table of its own rather than our rows in `autodialer_notices`: the gate reads the
    LATEST row there as the client's current statement, so an operator's row would displace
    the client's authorisation, and it could carry neither the client's attestation nor the
    D-637 provider and objective its CHECKs require.

    INSERT-only (hard rule 4): a mistaken entry is corrected by filing again, and the latest
    filing naming a number is what the operations screen shows. Mirrors migration
    `c4e1a9b7d305`, the source of truth.
    """

    __tablename__ = "a2p_number_filings"
    __table_args__ = (
        CheckConstraint("cardinality(filed_clis) > 0", name="names_a_number"),
        CheckConstraint("length(btrim(filing_reference)) > 0", name="reference_present"),
        Index("ix_a2p_number_filings_tenant_latest", "tenant_id", text("created_at DESC")),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    # E.164, as `autodialer_notices.declared_clis` holds them: business numbers we rent out.
    filed_clis: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    # A DATE, the day the filing was made, in IST.
    filed_on: Mapped[date] = mapped_column(Date, nullable=False)
    # What the telephone company or the voice platform gave back for the filing.
    filing_reference: Mapped[str] = mapped_column(Text, nullable=False)
    recorded_by_admin_id: Mapped[UUID] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class DataRightsRequest(PKMixin, TimestampMixin, Base):
    """One rights request a client's customer made of the client (D-943, DPDP §11-§14).

    The client is the Data Fiduciary; this is their desk. The 90-day clock
    (`RIGHTS_RESPONSE_DAYS`) runs from when the PERSON asked, which can be before anyone
    logged it, so `received_at` is entered and `due_at` is fixed from it by a CHECK.

    The person is named only by `subject_ref` — `compliance.export.subject_ref`, the handle
    the erasure register and the subject export already share — so the desk never holds a
    number. Answering an access or erasure request asks for the number again, on the export
    and erasure forms, which is what turns the handle back into a person.

    NOT append-only: a request is opened, then answered or refused once, by a CAS on
    `status`; each change also writes an `audit_log` row, which is the record.
    """

    __tablename__ = "data_rights_requests"
    __table_args__ = (
        CheckConstraint(f"kind IN {RIGHTS_REQUEST_KINDS!r}", name="kind_enum"),
        CheckConstraint(f"channel IN {RIGHTS_REQUEST_CHANNELS!r}", name="channel_enum"),
        CheckConstraint(f"status IN {RIGHTS_REQUEST_STATUSES!r}", name="status_enum"),
        CheckConstraint(
            f"outcome IS NULL OR outcome IN {RIGHTS_REQUEST_OUTCOMES!r}", name="outcome_enum"
        ),
        CheckConstraint(
            f"due_at = received_at + interval '{RIGHTS_RESPONSE_DAYS} days'",
            name="due_after_response_days",
        ),
        CheckConstraint(
            "((status = 'open') = (closed_at IS NULL)) AND ((status = 'open') = (outcome IS NULL))",
            name="closed_is_complete",
        ),
        CheckConstraint("subject_ref ~ '^[0-9a-f]{32}$'", name="subject_ref_shape"),
        Index(
            "ix_data_rights_requests_open_due",
            "tenant_id",
            "due_at",
            postgresql_where=text("status = 'open'"),
        ),
    )

    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    subject_ref: Mapped[str] = mapped_column(Text, nullable=False)
    received_at: Mapped[datetime] = mapped_column(nullable=False)
    due_at: Mapped[datetime] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, server_default="open")
    outcome: Mapped[str | None] = mapped_column(String(32))
    closed_at: Mapped[datetime | None]
    deletion_request_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("deletion_requests.id", ondelete="SET NULL")
    )
    created_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    closed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
