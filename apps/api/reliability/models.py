"""The reliability triad (BACKEND-PATTERNS §4, D-30). Infra tables — not tenant-RLS'd
(claimed by workers before/without tenant context); payloads may carry tenant ids but
access is service-internal only, never exposed through tenant-facing endpoints.
All claims are CAS via conditional UPDATE (rowcount 0 = lost the race)."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from apps.api.core.loadshed import LoadShedMode
from apps.api.db.base import Base, PKMixin

OUTBOX_STATUSES = ("pending", "published", "failed")
INBOX_STATUSES = ("processing", "enqueued", "processed", "failed")
IDEMPOTENCY_STATUSES = ("processing", "in_doubt", "completed", "failed")
LOAD_SHED_MODES: tuple[LoadShedMode, ...] = ("normal", "reduced", "emergency", "maintenance")
# WHYB Voice's own telemarketer registration (SEC-COMP §3). Declared beside the column
# it constrains so the CHECK and the service that writes it cannot drift apart.
TM_REGISTRATION_STATUSES: tuple[str, ...] = (
    "not_registered",
    "submitted",
    "active",
    "suspended",
    "revoked",
)


class OutboxMessage(PKMixin, Base):
    """Written in the SAME transaction as the domain write. Dispatcher polls
    oldest-first; >=5 attempts → failed (= outbox DLQ) + alert."""

    __tablename__ = "outbox_messages"
    __table_args__ = (
        CheckConstraint(f"status IN {OUTBOX_STATUSES!r}", name="status_enum"),
        Index("ix_outbox_pending", "status", "created_at"),
    )

    # **THIS COLUMN ROUTES NOTHING, IT NEVER HAS, AND IT IS BEING REMOVED.** Read that
    # before you believe the name: no reader anywhere branches on it — `dispatch_outbox`
    # publishes without it, and the arq queue a job lands on is chosen by its job name
    # (`core/queue.queue_for`, D-929) whatever this says. Believing otherwise is the
    # expensive mistake (an operator assuming notifications are isolated from CRM
    # deliveries when they share one worker's slots), which is why the warning sits
    # on the column rather than only beside the constant.
    #
    # D-217 closed D-162's fork by dropping it rather than by growing a second worker
    # fleet, in hard rule 8's two steps. **Step 1 has shipped and is this shape**: no
    # application statement names the column any more, migration `b7e4c1a90d38` gives it
    # a server default so both `INSERT`s can omit it, and `OutboxMessageRow` no longer
    # carries it. The database is now its only writer.
    #
    # **Step 2 is `DROP COLUMN`, and this declaration goes in that same change.** It is
    # still declared here because the column still exists and `orm_schema_fidelity_test`
    # compares the two — a model that lies about the schema is a worse defect than a
    # column awaiting its drop. `server_default` mirrors the migration so a fresh
    # `create_all` and a migrated database agree.
    queue: Mapped[str] = mapped_column(Text, nullable=False, server_default="default")
    job: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, object]] = mapped_column(JSONB, nullable=False)
    # "This exact side effect, once" — a PARTIAL UNIQUE index, so once-only is a database
    # fact rather than a check-then-write (migration e83b5d1a4c07, P6.7). NULL for the
    # rows that are legitimately not unique: the CRM fan-out writes one row per subscribed
    # endpoint and those are not duplicates of each other. Written only through
    # `enqueue_outbox_once`; the index is declared in the migration rather than here
    # because it is partial, which is a strategy the migration chooses (same reasoning as
    # every other partial index in this schema).
    dedupe_key: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="pending")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # The claim lease (migration 7c04ab5f9e26). The claim COMMITS — an uncommitted
    # attempt bump dies with the dispatcher that wrote it — so exclusivity cannot rest
    # on the `FOR UPDATE` locks that commit releases; it rests on this deadline instead.
    # NULL = nobody holds it; in the future = in flight; in the past = abandoned, and
    # the next claim tick picks it up with its attempt count intact. `status` keeps its
    # three values on purpose, so every existing reader of it stays correct.
    locked_until: Mapped[datetime | None]
    job_id: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None]
    # When a worker run of this message SUCCEEDED, written by the consumer rather than the
    # dispatcher, so a re-publish after a lost `published` mark is skipped instead of run
    # twice (`reliability.service.mark_outbox_consumed`, migration c8a4e2f7b913).
    consumed_at: Mapped[datetime | None]
    # When a published message with no `consumed_at` counts as lost (arq dropped it, its
    # run failed for good): `sweep_unconsumed_outbox` alarms and re-publishes it. Set at
    # publish for every job that keeps its payload until consumed; NULL for a row published
    # before migration f5a9c3e1d7b2 (payload already gone) and for `SCRUB_AT_PUBLISH_JOBS`.
    consume_by: Mapped[datetime | None]
    # The alembic revision a release must contain before its dispatcher may claim this row.
    # A migration that queues work stamps its own revision, so the release still running
    # between migrate and swap leaves the message for the code it was written for.
    min_revision: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now(), nullable=False
    )


class WebhookInboxEvent(PKMixin, Base):
    """Durable dedupe of engine events. Same (provider, event_key) with a DIFFERENT
    payload_hash = 409 (spoof/corruption signal). Redis SETNX on the delivery id
    stays the fast path; this row is the durable truth."""

    __tablename__ = "webhook_inbox_events"
    __table_args__ = (
        UniqueConstraint("provider", "event_key"),
        CheckConstraint(f"status IN {INBOX_STATUSES!r}", name="status_enum"),
    )

    provider: Mapped[str] = mapped_column(Text, nullable=False)
    event_key: Mapped[str] = mapped_column(Text, nullable=False)
    payload_hash: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="processing")
    event_name: Mapped[str | None] = mapped_column(Text)
    # How many times this same event arrived again after the first claim — the
    # "deduplicated" column of the webhook activity view (migration 2c8993164b46).
    duplicate_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    enqueued_at: Mapped[datetime | None]
    processed_at: Mapped[datetime | None]
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now(), nullable=False
    )


class EngineAgentRoute(Base):
    """(engine, engine_agent_ref) → (tenant_id, agent_id). The inbound routing table.

    Why this exists as its own table instead of a query against `agents`: an engine
    webhook arrives with the VENDOR's agent id and nothing else — no session, no
    tenant, no GUC — so resolving it means reading across tenants. `agents` is
    FORCE-RLS'd and MUST stay that way (hard rule 1), and the alternative (an RLS
    exemption, or running the resolver as the owner role) would punch a cross-tenant
    hole through the exact control the whole design rests on.

    So the resolver reads a table that is deliberately global and deliberately
    boring: two opaque ids and the pair they map to. It carries no PII and no call
    data, and being global is a property of routing, not a compromise of isolation.
    Written by the agent publish path in the SAME transaction that sets
    `agents.engine_agent_ref`, so the two cannot disagree.
    """

    __tablename__ = "engine_agent_routes"

    # Composite PK: (engine, engine_agent_ref) IS the natural key — the same vendor id
    # can exist on two engines during a migration and must resolve independently.
    engine: Mapped[str] = mapped_column(Text, primary_key=True)
    engine_agent_ref: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    agent_id: Mapped[UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    #: Set when this engine agent is an inbound line's (D-997): intake stamps the call's line
    #: from it. No foreign key, like `agent_id`: this table is global and un-RLS'd.
    inbound_line_id: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    #: Set when this engine agent is a campaign's own (D-1003): intake stamps the call's
    #: campaign from it, and the dial gate reads this campaign's verdict alone.
    campaign_id: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    #: When this engine agent's holder moved to another engine (D-1097). It stays, active, only
    #: to answer numbers its own engine holds; `agents/engine_moves` retires it once none are
    #: left. NULL for an engine agent in use.
    left_at: Mapped[datetime | None]

    # THE TWO DRIFT SWEEPS' RECORDS, declared here late (P4.3).
    #
    # Six live columns, created by `d4b8e1c73f05` and `a7c31e05b8d4`, written by
    # `agents/reconciliation.py` and `kb/reconciliation.py`, read by two ops summaries —
    # and absent from this model, so `alembic revision --autogenerate` compared them
    # against metadata that did not mention them and would have proposed DROPPING all
    # six. CLAUDE.md's workflow is "autogenerate + hand-review diff"; an unreviewed
    # accept would delete the record that the drift exemption above spends fourteen lines
    # justifying.
    #
    # WHY THEY LIVE ON THE ROUTE ROW rather than on `agents`, restated because a reader
    # arriving at these six will ask: this row STANDS FOR one vendor-side agent object,
    # and both sweeps need a global work queue ordered by staleness plus a cross-tenant
    # ops summary — neither of which a tenant session can ask of a FORCE-RLS'd `agents`.
    # Putting them here is what lets `agents` keep its policy (hard rule 1).
    #
    # Each `*_state` holds a verdict from a fixed vocabulary and the two timestamps are
    # timestamps: no prompt, no disclosure line, no source name, no engine handle. That
    # is what keeps this globally-readable table free of anything a tenant owns.
    drift_state: Mapped[str | None] = mapped_column(Text)
    drift_checked_at: Mapped[datetime | None]
    drift_detected_at: Mapped[datetime | None]
    kb_drift_state: Mapped[str | None] = mapped_column(Text)
    kb_drift_checked_at: Mapped[datetime | None]
    kb_drift_detected_at: Mapped[datetime | None]

    # THE VENDOR AGENT'S WEBHOOK ENDPOINT (migration f3a8c61d2e57, D-678). An engine that
    # signs each delivery with a per-endpoint secret needs the receiver to find that secret
    # with no tenant in hand, which is the question this row already answers. The secret is
    # an envelope under the engine intake key (`reliability/engine_intake_keys.py`); the
    # five envelope columns and `webhook_id` are all set or all NULL (CHECK).
    webhook_id: Mapped[str | None] = mapped_column(Text)
    webhook_secret_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    webhook_secret_nonce: Mapped[bytes | None] = mapped_column(LargeBinary)
    webhook_secret_dek_wrapped: Mapped[bytes | None] = mapped_column(LargeBinary)
    webhook_secret_dek_nonce: Mapped[bytes | None] = mapped_column(LargeBinary)
    webhook_secret_kek_version: Mapped[int | None] = mapped_column(Integer)
    webhook_checked_at: Mapped[datetime | None]
    #: Which attested per-minute price (`platform_engine_minute_prices.rate_key`) a call on
    #: this vendor agent is metered at. NULL means the engine's `platform` rate.
    engine_rate_key: Mapped[str | None] = mapped_column(Text)
    #: When `engine_rate_key` last took a different value (migration d7e2a9c4f1b6). The meter
    #: reads it to tell a voice moved mid-call (D-987) from a call on an unchanged route;
    #: `updated_at` cannot, because the drift, knowledge and webhook sweeps bump it hourly.
    #: NULL: not known to have changed, read as not moved.
    rate_key_changed_at: Mapped[datetime | None]
    #: The model of OUR language-model key the vendor agent was published on (D-764,
    #: migration a4c8e1f6b2d9); NULL when it answers on the engine's own model. The meter
    #: costs the call's tokens at this model's attested price.
    engine_own_model: Mapped[str | None] = mapped_column(Text)
    #: The agent's "Business facts" knowledge document at the vendor (D-678) and the digest of
    #: the facts it holds, so a republish with unchanged facts sends nothing. Both or neither.
    facts_kb_ref: Mapped[str | None] = mapped_column(Text)
    facts_digest: Mapped[str | None] = mapped_column(Text)
    #: The header our in-call actions carry at this vendor agent (migration e8a4c2f17b39),
    #: sealed under `PLATFORM_KEK`; all five set or all NULL (CHECK). Read by
    #: `worker/engine_actions.py` to verify a call and by `reliability/engine_actions.py`
    #: to send it again.
    action_secret_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    action_secret_nonce: Mapped[bytes | None] = mapped_column(LargeBinary)
    action_secret_dek_wrapped: Mapped[bytes | None] = mapped_column(LargeBinary)
    action_secret_dek_nonce: Mapped[bytes | None] = mapped_column(LargeBinary)
    action_secret_kek_version: Mapped[int | None] = mapped_column(Integer)
    #: The secret the vendor signs this agent's caller lookups with (migration a9c4e2f7d138,
    #: D-716). The vendor mints it and shows it once, so we hold the only copy we can read;
    #: sealed under `PLATFORM_KEK`, all five set or all NULL (CHECK).
    call_start_secret_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    call_start_secret_nonce: Mapped[bytes | None] = mapped_column(LargeBinary)
    call_start_secret_dek_wrapped: Mapped[bytes | None] = mapped_column(LargeBinary)
    call_start_secret_dek_nonce: Mapped[bytes | None] = mapped_column(LargeBinary)
    call_start_secret_kek_version: Mapped[int | None] = mapped_column(Integer)
    #: What this engine agent's last successful publish sent (migration e4b9d2a7f160): the
    #: digest of the adapter's publish view (`engine/publish_view.publish_digest`) and its
    #: sizes, so the admin screen can say whether a publish now would change it. A digest and
    #: counts, never the payload (hard rule 2). Digest and timestamp both set or both NULL.
    published_digest: Mapped[str | None] = mapped_column(Text)
    published_instructions_chars: Mapped[int | None] = mapped_column(Integer)
    published_greeting_chars: Mapped[int | None] = mapped_column(Integer)
    published_payload_bytes: Mapped[int | None] = mapped_column(Integer)
    #: Characters of the company training left out so the instructions fit (0: none).
    published_training_cut_chars: Mapped[int | None] = mapped_column(Integer)
    published_at: Mapped[datetime | None]

    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now(), nullable=False
    )


class PlatformState(Base):
    """Single-row global switchboard: the load-shed mode AND the big red switch.

    BACKEND-PATTERNS §6 requires the load-shed mode to be DURABLE in Postgres (Redis
    is only its cache) so a Redis flush cannot silently re-open a service an operator
    shut. The outbound halt lives in the same row because it is the same question —
    "is the platform allowed to do work right now" — and one row means one read.

    Not tenant-scoped and deliberately not RLS'd: it is global by definition. Its switches
    are written only through the audited admin ops surface (step-up confirmation, §7).
    """

    __tablename__ = "platform_state"
    __table_args__ = (
        CheckConstraint("id = 1", name="singleton"),
        CheckConstraint(f"load_shed_mode IN {LOAD_SHED_MODES!r}", name="load_shed_enum"),
        CheckConstraint(
            f"tm_registration_status IN {TM_REGISTRATION_STATUSES!r}", name="tm_status_enum"
        ),
        # An active registration that cannot name itself is a claim, not a fact — the
        # same rule `dlt_registrations` applies to the client's PE.
        CheckConstraint(
            "tm_registration_status <> 'active' "
            "OR (tm_id IS NOT NULL AND tm_registered_at IS NOT NULL)",
            name="tm_active_is_identified",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False, default=1)
    load_shed_mode: Mapped[str] = mapped_column(String, nullable=False, server_default="normal")
    # The big red switch (FLOWS §5): halts ALL tenants' outbound dispatch at once.
    outbound_halted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    halt_reason: Mapped[str | None] = mapped_column(Text)
    # Why the platform was slowed: written with `load_shed_mode`, cleared on `normal`.
    load_shed_reason: Mapped[str | None] = mapped_column(Text)
    changed_by: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    changed_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    # WHYB Voice's OWN telemarketer registration (SEC-COMP §3). One fact for the whole
    # platform, so it lives here rather than per-tenant: N copies of one registration
    # eventually disagree, and the launch gate would then depend on which copy it read.
    # The per-tenant half — the client's Principal Entity — is `dlt_registrations`.
    tm_registration_status: Mapped[str] = mapped_column(
        String, nullable=False, server_default="not_registered"
    )
    tm_id: Mapped[str | None] = mapped_column(Text)
    tm_registered_at: Mapped[datetime | None]
    # When WE last checked with the registrar. A registration can be suspended
    # underneath us, so "we believed it on this date" is a different fact from
    # "it was granted on this date".
    tm_verified_at: Mapped[datetime | None]
    # Not a switch: the last answer our developer workspace gave to "are you on our Cartesia
    # key for the voice?", written by the hourly Studio check and Studio ready
    # (`tenancy/engine_workspace.record_developer_studio_check`). One workspace for the
    # platform, so one fact here; the client voice picker reads it (D-806).
    studio_developer_ready: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false"
    )
    # Not a switch: what our developer workspace last confirmed from `GET /workspace`, its
    # `callRetentionDays` and `planRetentionDays`, written by the hourly retention sweep
    # (`tenancy/engine_workspace.record_developer_retention`, D-809). The same facts
    # `tenant_engine_workspaces.retention_*` hold for a client workspace;
    # `workers/recording_watch` reads them for calls held in the developer workspace.
    developer_retention_days: Mapped[int | None] = mapped_column(Integer)
    developer_retention_plan_days: Mapped[int | None] = mapped_column(Integer)
    developer_retention_checked_at: Mapped[datetime | None]
    # Not a switch: what our developer workspace last answered about our Google key (D-834),
    # written by `tenancy/engine_workspace.record_developer_own_model_check`, as
    # `tenant_engine_workspaces.own_model_*` is for a client workspace. Free-trial agents
    # answer on that key there, so the switch-on readiness and the hourly repair read it.
    own_model_developer_enabled_at: Mapped[datetime | None]
    own_model_developer_checked_at: Mapped[datetime | None]
    own_model_developer_error_code: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now(), nullable=False
    )


class IdempotencyRecord(PKMixin, Base):
    """scope_key is an HMAC fingerprint of tenant/user — raw ids never stored.
    request_hash mismatch on the same key = 409; COMPLETED replays the stored
    response with an Idempotent-Replayed header. TTL ~24h via expires_at sweep."""

    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("scope_key", "route", "method", "idempotency_key"),
        CheckConstraint(f"status IN {IDEMPOTENCY_STATUSES!r}", name="status_enum"),
        Index("ix_idempotency_expiry", "expires_at"),
    )

    scope_key: Mapped[str] = mapped_column(Text, nullable=False)
    route: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    request_hash: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="processing")
    # Minted on every take of the record; the terminal writers match on it so a holder
    # whose lease lapsed cannot report into its successor's claim
    # (`reliability.service._IDEMPOTENCY_HELD_BY_CLAIM`). NULL only on rows written
    # before migration a6d2f8c41e97.
    claim_nonce: Mapped[UUID | None] = mapped_column(PgUUID(as_uuid=True))
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_payload: Mapped[dict[str, object] | None] = mapped_column(JSONB)
    expires_at: Mapped[datetime] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now(), nullable=False
    )
