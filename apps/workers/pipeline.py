"""Post-call pipeline (TRD §8, FLOWS §6). Idempotent, keyed by call.

    ingest_engine_event → (authenticated fetch is the TRUTH)
      persist call → recording copy → transcript + redaction → extraction →
      lead upsert → metering → hot-lead notification

Three properties this file exists to guarantee:

1. **The webhook is a hint, the fetch is the truth** (D-31). Every job re-reads the
   execution from the engine rather than trusting the payload that woke it. That is
   what makes a duplicate webhook, a poller rediscovery and a manual replay all
   converge on the same result.
2. **`completed` is the trigger, not `disconnected`.** Cost, recording and transcript
   are null until then (TRD §5), so a pipeline that fired on disconnect would meter
   zeros and store an empty transcript. `snapshot.billable_ready` is that gate.
3. **Every step is re-runnable.** Upserts, not inserts; CAS on status transitions;
   `usage_events` written once per (call, unit) because the ledger is append-only and
   a double-run would double-bill (hard rule 4 + 7). Both jobs lean on this: neither
   would be allowed a retry ladder without it.

Both jobs also share ONE failure policy — `_is_transient` decides, `_abandon_ingest` and
`_abandon_post_call` act on it — because arq 0.28 retries a job only for `arq.Retry`,
and a job that signals "try again" by re-raising is a job with `max_tries` in name only.

SLO: lead visible in the client dashboard under 2 minutes after hangup — measured with
`record_pipeline_lag`, not assumed.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from typing import Any, Final, Literal, NoReturn, cast
from uuid import UUID

from arq import Retry
from sqlalchemy import Numeric, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession
from whyb_shared import gnani_speech
from whyb_shared.backoff import ladder_delay_s
from whyb_shared.business_outcomes import BusinessOutcome, LeadMove, match_outcome
from whyb_shared.call_script import CallScript, compile_call_script
from whyb_shared.cut_off import UNHEARD_LABEL, likely_cut_off
from whyb_shared.engine import (
    SARVAM_DEFAULT_LLM,
    SARVAM_VOICE_PROVIDER,
    ExecutionSnapshot,
    said_notices,
)
from whyb_shared.events import (
    TERMINAL_STATUSES,
    CallBackupUsage,
    CallInsights,
    CallLlmUsage,
    TranscriptTurn,
)
from whyb_shared.extraction import (
    ExtractionOutput,
    ExtractionSchemaSpec,
    MomentsBrief,
    OutcomeTag,
    asserts_feeling,
    clip_headline,
    genders_a_person,
    goal_verdict,
    next_step_owner,
    owner_step,
    refusal_reason_of,
    spell_business_name,
    withheld_moment_kinds,
    without_feelings,
)
from whyb_shared.lead_fields import with_core
from whyb_shared.opening_notices import NONE_SAID, SaidNotices

from apps.api.agents import assignment, call_mistakes
from apps.api.agents import call_outcomes as agent_outcomes
from apps.api.agents.call_rules import owner_rules
from apps.api.agents.field_suggestions import queue_on_repeat
from apps.api.agents.languages import platform_default_language
from apps.api.agents.lead_fields import business_type_label
from apps.api.agents.llm_models import resolve_call_model
from apps.api.agents.models import AgentPurpose
from apps.api.agents.service import UNCONFIRMED_ENGINE_CALL_PREFIX, unconfirmed_engine_call_id
from apps.api.agents.speech_stops import keep_speech_stops
from apps.api.agents.turn_checks import claims_done, without_lines
from apps.api.agents.voices import voice_tier
from apps.api.billing.ai_quota import cache_log_fields, new_assist_ref, record_ai_assist_usage
from apps.api.billing.caps import (
    CAPS_CTE,
    announce_cap_headroom,
    cap_fullness,
    lock_tenant_spend_state,
    over_cap_sql,
    read_spend_counters,
)
from apps.api.billing.cost_attestations import (
    GNANI_VOICE_SUBJECT,
    SARVAM_VOICE_SUBJECT,
    CostSubject,
    attested_cost,
)
from apps.api.billing.engine_minutes import (
    ATTESTED_MINUTE_ENGINES,
    MinuteCost,
    TransferredLine,
    client_voice_tier,
    engine_minute_cost,
)
from apps.api.billing.lots import CallDemand
from apps.api.billing.models import (
    ASSIST_FEATURE_CALL_EXTRACTION,
    LLM_CACHED_UNIT_TYPE,
    UsageEvent,
)
from apps.api.billing.plans import (
    IST,
    OVERAGE_RATE_SECOND_SQL,
    ist_billing_month,
    month_pricing_instant,
    plan_in_effect_sql,
)
from apps.api.billing.rates import (
    CACHED_TOKENS_PER_UNIT,
    MONEY_Q,
    PREPAID_TIERS,
    ROUNDING,
    VALUE_VOICE_TIER,
    VoiceTier,
    billed_llm_name,
    cached_input_inr_per_unit,
    client_billed_minutes,
    client_billed_seconds,
    llm_inr_per_ktok,
    llm_price_is_billable,
    llm_surcharge_applies,
    llm_surcharge_billed_inr,
)
from apps.api.billing.service import (
    BASE_OVERAGE_RUNG,
    LEDGER_RUNG_KEY,
    UNSURCHARGED_MODEL,
    charge_for_call,
    lock_tenant_credits,
    month_increment,
    plan_tier_of,
    rate_card_at,
)
from apps.api.billing.trials import TRIAL_COVERED_META_KEY, trial_covers
from apps.api.billing.tts_speaking_rate import TTS_CHARACTERS_META_KEY, bump_speaking_rate
from apps.api.billing.tts_volume import (
    CHARS_PER_KCHAR,
    PLAN_BILLED_VOICE,
    PLAN_BILLED_VOICE_TIER,
    bump_cartesia_volume,
)
from apps.api.callbacks.on_call import restate_calls
from apps.api.campaigns.notes import CALL_JOB_FIELDS_SQL, CALL_JOB_JOINS
from apps.api.campaigns.platform_line_answer import answered_by_platform_line
from apps.api.compliance.call_notices import AI_NOTICE_SQL, RECORDING_NOTICE_SQL
from apps.api.compliance.consent import record_recording_notice
from apps.api.compliance.deletion import refile_erasure_for_late_records
from apps.api.compliance.disclosure import disclosure_spoken
from apps.api.compliance.optout import (
    DETECTED_POST_CALL,
    OptOutSignal,
    detect_opt_out,
    normalize_utterance,
    record_call_optout,
)
from apps.api.compliance.service import credits_exhausted
from apps.api.compliance.spoken_consent import check_call as check_spoken_consent
from apps.api.core.alerting import (
    alert,
    record_pipeline_lag,
    record_reconciliation_listing_incomplete,
    record_reconciliation_repair,
)
from apps.api.core.errors import ProblemError
from apps.api.core.logging import get_logger
from apps.api.core.observability import set_span_attributes, span, tracing_enabled
from apps.api.core.queue import WORKER_MAX_TRIES, enqueue, job_id_for, job_try
from apps.api.core.redis import get_redis
from apps.api.core.settings import get_settings
from apps.api.crm.outcomes import CallFacts, derive_outcome, hint_of
from apps.api.crm.service import emit_lead_created, emit_lead_updated
from apps.api.crm.step_progress import StepProgress, holder_script, stored_progress
from apps.api.db.base import uuid7
from apps.api.db.result import rowcount_of
from apps.api.db.session import tenant_session, untenanted_session
from apps.api.engine import acting_engine_name, get_engine, on_the_jobs_engine, sweeps_every_engine
from apps.api.engine.acting import handle_pattern
from apps.api.engine.recording_source import EngineRecordingSource
from apps.api.forwarding.save_number import queue_if_booked
from apps.api.forwarding.testing import (
    claim_inbound_call,
    is_forwarding_leg,
    meter_test_arrival,
)
from apps.api.ingest.service import normalize_phone
from apps.api.insights import detection as gap_detection
from apps.api.insights import service as gap_service
from apps.api.integrations import events as integration_events
from apps.api.integrations import service as integrations
from apps.api.integrations.service import subscribed_endpoint_sql
from apps.api.ops.model_pricing import attested_tts_prices
from apps.api.reliability.service import (
    enqueue_outbox_once,
    mark_inbox_failed,
    mark_inbox_processed,
)
from apps.api.teach.pinned import list_pinned, pairs_of
from apps.api.team_alerts import service as team_alerts
from apps.api.tenancy.business_copy import capabilities_for
from apps.api.tenancy.business_profile import BUSINESS_LANGUAGE_SQL
from apps.workers import (
    call_language,
    call_timeline,
    reading_truth,
    step_progress,
    step_truth,
    storage,
)
from apps.workers import extraction as extraction_module
from apps.workers.after_call_callbacks import (
    book_requested_callback,
    callback_number,
    number_to_ring,
)
from apps.workers.agent_jobs import script_outline
from apps.workers.caller_evidence import brief_texts, without_borrowed
from apps.workers.caller_name import self_names, without_self_names
from apps.workers.engine_delivery import (
    UNSTATED_STATUS,
    FindsPlacedCalls,
    awaiting_transcript,
    execution_truth,
    placed_call_id,
    post_call_truth,
    seal_listing,
    talked,
)
from apps.workers.engine_outage import (
    TRANSIENT_ENGINE_CODES,
    OutageStreak,
    engine_unavailable,
)
from apps.workers.engine_signals import record_call_problem
from apps.workers.extraction import (
    MODEL_FAILURE,
    CallSetting,
    OfflineExtractor,
    SarvamExtractor,
    extract_call,
    model_answered,
)
from apps.workers.fleet_walk import FLEET_WALK_DEADLINE, WalkBudget, WalkCursor
from apps.workers.handoff import settle_handoff
from apps.workers.job_failure import note_inbox_failed
from apps.workers.moments import (
    derive_moments,
    field_backed,
    merge_moments,
    model_moments,
    prompt_line_turns,
)
from apps.workers.reading_truth import CALLED_OFF_SQL
from apps.workers.redaction import redact
from apps.workers.set_aside import set_aside, set_aside_ids
from apps.workers.storage import (
    RecordingNotReadyError,
    RecordingUnavailableError,
    StorageUnavailableError,
    archive_payload,
    copy_recording,
    payload_key,
)

log = get_logger(__name__)

#: `billing.service.INBOUND_CUTOVER_JOB`, RESTATED AS A LITERAL RATHER THAN IMPORTED, and
#: the duplication is deliberate and tested rather than accidental.
#: `scripts/check_job_wiring.py` resolves a job name only as a literal or a module-level
#: constant IN THE FILE THAT ENQUEUES IT — deliberately shallow, because "a deeper
#: resolver would be a small interpreter with its own bugs" — and an unresolvable name is
#: precisely the hole its shape 3 hides in. The choice was between a second spelling with
#: a test holding it in step, and an exemption in `DYNAMIC_ENQUEUE_SITES` claiming this
#: name cannot be read when it plainly can. `CreditReason` beside `CREDIT_REASONS` is the
#: precedent for the first; `tests/inbound_credit_cutover_test.py` is the test.
INBOUND_CUTOVER_JOB = "apply_inbound_credit_state"


def _party_e164(raw: str | None) -> str | None:
    """A vendor's spelling of a phone number, in OUR canonical form.

    **THE VENDOR'S STRING WAS BEING USED AS A KEY, AND IT IS NOT ONE.** `_first_e164`
    returns whatever the engine printed — a vendor may carry the number in several places
    and normalise none of them — and that string went straight
    into `calls.from_e164`/`to_e164` and into `leads.phone_e164`, which is a THIRD of
    `UNIQUE(tenant_id, phone_e164, agent_id)`. Every other producer of those columns
    already goes through `ingest.normalize_phone` (the webhook path, `record_call_optout`,
    `subject_phone`, the DNC and consent routes), so the engine was the one door into the
    two tables that let an unnormalised spelling in. Three things break on it, and none
    of them raises:

    * **One caller becomes two leads.** `+919876543210` on one call and `+91 98765 43210`
      on the next are two rows under one person, so the repeat-caller flag never flips and
      the client's CRM shows the same customer twice.
    * **The dial gate stops protecting them.** `compliance.check_dispatch` compares
      `phone_e164` to `dnc_list.phone_e164` with `=`, and the DNC list is stored
      normalised. `+91 98765 43210` passes the India-prefix check and misses the DNC row,
      so `POST /v1/leads/{id}/call` rings a number on the do-not-call list — a TCCCPR
      violation with a timestamp on it.
    * **A DPDP erasure cannot find them.** `workers/retention.execute_deletion_request`
      matches `calls.from_e164 = :phone` and `leads.phone_e164 = :phone` against the
      normalised number on the request, so the un-normalised rows are unreachable by the
      one query in this repository with a statutory clock on it (DPDP §12).

    **IT FALLS BACK TO THE RAW STRING RATHER THAN DROPPING IT.** `normalize_phone` returns
    None rather than guessing a country, and that refusal is right — but here the
    alternative to a number we cannot canonicalise is NO number, which loses the call's
    only link to its subject and the lead its only key. Keeping what the vendor said is
    exactly today's behaviour for that case; the un-canonicalisable value stays visible in
    the CRM where a human can see it. It never invents a country and never edits a digit.

    The one exception is a value with no digit in it, the network's word for a withheld
    caller ID: that names nobody, and kept as a key it made every withheld caller one lead.
    """
    if raw is None or not any(c.isdecimal() for c in raw):
        return None
    return normalize_phone(raw) or raw


POSTCALL_JOB = "run_post_call_pipeline"
#: `ingest_engine_event`'s answer when a run of the call's pipeline is already queued or going.
PIPELINE_DEDUPED: Final = "pipeline_deduped"
#: `payload["source"]` of the ingest jobs `worker/voice_service.queue_ingest` writes.
VOICE_CALL_SOURCE: Final = "voice_call"
INGEST_JOB = "ingest_engine_event"
# A name this module ENQUEUES rather than defines, as a constant so
# `tests/job_registration_test.py` can check it against `settings.FUNCTIONS`. Declared beside
# the enqueuer so `apps/api` never imports `apps/workers` to name a job; the job itself lives
# in `workers/outbound_webhooks.py`.
OUTBOUND_WEBHOOK_JOB = "deliver_outbound_webhook"
#: The client's after-call actions for one finished call (D-700), registered in
#: `workers/settings.py` from `workers/client_actions.run_after_call_actions`.
AFTER_CALL_ACTIONS_JOB = "run_after_call_actions"
#: A call's language pass, queued last by STEP 10 (D-931); `call_translation.JOB_NAME`.
LANGUAGE_PASS_JOB = "translate_call_job"
#: Follow-ups after a finished call (D-940); `workers/follow_ups.follow_up_call_ended`.
FOLLOW_UP_CALL_ENDED_JOB = "follow_up_call_ended"

# --- stage spans --------------------------------------------------------------
#
# `traced_job` gives this file ONE span per job, which answers "the lead took four
# minutes" with "yes it did". The stages below are what turn that into an answer: each
# `span("pipeline.…")` is a child of the job span, so the trace reads as a flame graph
# of the things this pipeline actually does and the model round trip inside
# `extract_call` — the usual culprit — is a bar you can see rather than a bar you infer.
# The recording copy has one too, and it is not decoration: it is the only stage that
# waits on a THIRD PARTY's network, so "the lead took four minutes" is answered by it
# more often than by anything else, and its `outcome` says whether it fetched at all.
#
# Attributes are ids, counts and durations, nothing else (hard rule 6). Note what is
# NOT written: no field names, no summary, no transcript length in characters keyed as
# `transcript_*` — `transcript`, `text`, `extraction` and `payload` are all REDACT_KEYS
# substrings, so a key containing them is refused by `sanitize_attributes` before its
# value is even looked at. The names here are chosen to pass that filter honestly, not
# to slip past it.


def _job_span() -> Any:
    """The enclosing `traced_job` span, or None when tracing is off.

    Used to stamp the pipeline's own SLO number onto the trace. The opentelemetry
    import is local and guarded: workers are not the latency path, but this module is
    imported by `apps/workers/settings.py` at boot and the SDK must stay unimported
    when no collector is configured (the subprocess assertion in tracing_test.py).
    """
    if not tracing_enabled():
        return None
    from opentelemetry.trace import get_current_span

    active = get_current_span()
    return active if active.get_span_context().is_valid else None


# --- tenant resolution --------------------------------------------------------


async def _resolve_agent(
    session: AsyncSession, engine: str, engine_agent_ref: str | None
) -> tuple[UUID, UUID] | None:
    """engine_agent_ref → (tenant_id, agent_id). The ONLY bridge from their id space to
    ours; an adapter must never guess a tenant (hard rule 1).

    Reads `engine_agent_routes`, not `agents`: at this point there is no session and no
    tenant, so the lookup is inherently cross-tenant — and `agents` is FORCE-RLS'd and
    stays that way. The routing table exists precisely so this resolution never needs
    an RLS exemption.
    """
    if not engine_agent_ref:
        return None
    row = (
        await session.execute(
            text(
                "SELECT tenant_id, agent_id FROM engine_agent_routes "
                "WHERE engine_agent_ref = :ref AND engine = :engine AND active"
            ),
            {"ref": engine_agent_ref, "engine": engine},
        )
    ).first()
    return (row[0], row[1]) if row else None


#: A route switched off AFTER the call began: the call was taken by an agent we still owned,
#: so it is ours to record. A publish that recreates an agent retires the old copy's route
#: once no call is connected and concluding
#: an experiment retires its arms' routes at once (`agents/experiments.py`); the results of a
#: call that had just ended are still on their way then, and the poller re-reads them later.
#: `updated_at` is the instant the route went inactive: the writers of a route's other columns
#: (publish, secrets, drift sweeps) act on active routes.
_RETIRED_ROUTE_SQL: Final = (
    "SELECT tenant_id, agent_id FROM engine_agent_routes WHERE engine_agent_ref = :ref "
    "AND engine = :engine AND NOT active AND updated_at >= :began"
)


async def _route_of_call(
    engine: str, engine_agent_ref: str | None, snapshot: ExecutionSnapshot
) -> tuple[UUID, UUID] | None:
    """The (tenant, agent) a call belongs to: its agent's active route, else a route retired
    after the call began. Never for an account under erasure, whose routes were withdrawn so
    that nothing more is written for it (`retention._WITHDRAW_ROUTES_SQL`). A call that began
    after its route was retired keeps `_withdrawn_route_tenant`'s alarm (D-189)."""
    async with untenanted_session() as session:
        resolved = await _resolve_agent(session, engine, engine_agent_ref)
        began = snapshot.started_at or snapshot.ended_at
        if resolved is not None or not engine_agent_ref or began is None:
            return resolved
        row = (
            await session.execute(
                text(_RETIRED_ROUTE_SQL),
                {"ref": engine_agent_ref, "engine": engine, "began": began},
            )
        ).first()
    if row is None:
        return None
    tenant_id = UUID(str(row[0]))
    async with tenant_session(tenant_id) as session:
        erased = (
            await session.execute(
                text("SELECT EXISTS (SELECT 1 FROM tenant_erasure_requests WHERE tenant_id = :t)"),
                {"t": tenant_id},
            )
        ).scalar()
    return None if erased else (tenant_id, UUID(str(row[1])))


async def _withdrawn_route_tenant(
    session: AsyncSession, engine: str, engine_agent_ref: str | None
) -> UUID | None:
    """The tenant a ref USED to belong to, when `_resolve_agent` found nothing.

    Only ever called on the miss path, and only to make the alarm actionable. "We have
    never heard of this agent" and "this agent's account was erased and its number is
    still pointed at the voice platform" are the same silence to `_resolve_agent` and
    completely different jobs for whoever is paged: the first is a mis-provisioned agent
    (`engine_agent_unmapped` has always meant that), the second is a telephony number
    somebody has to go and release, and it can only be discovered by a stranger ringing
    it (D-189, `workers/retention._WITHDRAW_ROUTES_SQL`).

    A tenant id is an id, so hard rule 6 permits it in the alert; the number that is
    still routed is not ours to log.
    """
    if not engine_agent_ref:
        return None
    row = (
        await session.execute(
            text(
                "SELECT tenant_id FROM engine_agent_routes "
                "WHERE engine_agent_ref = :ref AND engine = :engine AND NOT active"
            ),
            {"ref": engine_agent_ref, "engine": engine},
        )
    ).first()
    return UUID(str(row[0])) if row else None


# --- job 1: ingest ------------------------------------------------------------

# The same ladder, and the same reasoning, as `outbound_webhooks.RETRY_BACKOFF_S`: one
# entry shorter than the budget because the last attempt has nothing after it, and real
# backoff rather than a flat re-poll — an engine that is restarting wants half a minute,
# and an engine that is genuinely down should not be re-hit every few seconds.
RETRY_BACKOFF_S: tuple[float, ...] = (30.0, 120.0)


def _is_transient(exc: BaseException) -> bool:
    """Is another attempt capable of a different outcome?

    A `ProblemError` is the engine layer's considered verdict, so it is read as one
    (`engine_outage.engine_unavailable`: a 5xx or an unanswered request retries, a 4xx does
    not). Any OTHER exception is our own infrastructure failing mid-job — a database blip, a
    Redis hiccup — and those are blips by nature; a genuine bug retries three times and
    stops, which is a cheap price for not dropping an at-most-once call on a transient fault.
    """
    if isinstance(exc, ProblemError):
        return engine_unavailable(exc)
    return True


def _abandon_detail(exc: Exception, attempt: int) -> str:
    """The terminal alarm's sentence. An engine that is not answering is said so, because
    the call is not lost: the reconciliation sweeps re-drive it once the engine answers."""
    if engine_unavailable(exc):
        return (
            f"{type(exc).__name__} after {attempt} attempt(s): the voice platform is not "
            "answering; the reconciliation sweeps re-drive this call once it answers"
        )
    if _is_transient(exc):
        return f"{type(exc).__name__} after {attempt} attempt(s)"
    return f"{type(exc).__name__} is permanent, not retried"


async def _abandon_ingest(
    *, inbox_row_id: Any, exc: Exception, attempt: int, execution_id: str
) -> NoReturn:
    """Record the failure on the inbox row, then either ask for a retry or stop loudly.

    **`arq.Retry`, not a bare `raise`.** arq 0.28 retries a job only for `Retry`,
    `RetryJob` or `CancelledError`; every other exception sets `finish=True` and the job
    leaves the queue after ONE attempt (`arq/worker.py`, the `else` branch in `run_job`'s
    handler). This function used to signal "try again later" by re-raising whatever it
    caught, so `WorkerSettings.max_tries = 3` was decorative here and a fetch that failed
    on a network blip was a call that only the 10-minute poller could recover.

    The inbox row is marked FAILED either way, which is what makes the key re-claimable:
    `claim_inbox_event` re-claims a `failed` row by CAS, so neither a blip nor a terminal
    rejection may permanently poison an at-most-once event key.
    """
    await note_inbox_failed(inbox_row_id, exc)
    if _is_transient(exc) and attempt < WORKER_MAX_TRIES:
        raise Retry(defer=ladder_delay_s(RETRY_BACKOFF_S, attempt)) from exc
    # Give up loudly, whether the budget ran out or the engine rejected the read
    # outright. A silent stop is indistinguishable from "no events happened", and this
    # one costs a call: the poller only re-drives executions the engine will still list.
    alert(
        "WORKER_TERMINAL",
        "engine_ingest_abandoned",
        detail=_abandon_detail(exc, attempt),
        execution_id=execution_id,
    )
    raise exc


def _ingest_target(payload: dict[str, Any]) -> tuple[str, str, Any]:
    """The engine, the execution and the inbox row this job runs on — or a PERMANENT
    failure, exactly as `_post_call_target` reports one for the other job.

    A job payload with no usable `execution_id` cannot be fixed by waiting: the same dict
    is parsed three identical times. Reported as a `validation` ProblemError so the ONE
    transient/permanent split (`_is_transient`) classifies it, rather than a bare KeyError
    escaping the failure policy — which is what it used to do, and arq finishes a job on
    the first attempt for anything that is not `arq.Retry`.

    Ids only in the message, never the payload (hard rule 6).
    """
    try:
        return (
            str(payload.get("engine") or "fake"),
            str(payload["execution_id"]),
            payload.get("inbox_row_id"),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise ProblemError(
            kind="validation",
            code="ingest_payload_invalid",
            title="Unusable engine-event job payload",
            detail="The ingest job was enqueued without a usable execution id.",
        ) from exc


@on_the_jobs_engine
async def ingest_engine_event(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """Enqueued by the voice-runtime receiver and by the reconciliation poller.

    Does the minimum that must happen synchronously with the event: fetch the truth,
    resolve the tenant, upsert the call row so the dashboard's live tile is right, and
    hand off to the heavy pipeline only once the engine says the call is complete.

    **THE FAILURE POLICY WRAPS THE WHOLE JOB, and it did not use to (D-148).** Two of this job's
    five steps were inside a `try` — the engine fetch and the enqueue — and the three
    between them were not: `_resolve_agent`, `_upsert_call` (which is where the call row
    and the A/B arm attribution are written) and `mark_inbox_processed`. A database blip
    in any of those raised bare, so arq 0.28 finished the job after ONE attempt
    (`arq/worker.py::run_job` retries only for `Retry`/`RetryJob`/`CancelledError`), NO
    alert fired, and the inbox row was left in `processing` — which `claim_inbox_event`
    answers `duplicate` for the whole `CLAIM_LEASE`, so a vendor retry inside those ten
    minutes was dropped too. Measured on a real worker before the fix: 1 attempt, 0
    alerts, row still `processing`. The 10-minute poller bounded the damage, which is
    exactly the inversion `_abandon_ingest` exists to prevent — the ladder is the fast
    recovery and the poller is the guarantee, not the other way round.

    So the stages live in `_ingest_stages` and this wrapper owns the policy, the same
    shape `run_post_call_pipeline` already used. No stage has to remember one, and none
    of them can quietly opt out.

    **The inbox row is closed LAST.** `processed` is what makes the webhook permanently
    deduped, so it may only be written once every side effect this job owes has actually
    been queued. Marking it before the enqueue meant a crash in between left the event
    deduped forever and the pipeline never queued — bounded by the poller, but backwards.
    """
    # arq's number, never ours: a `job_try` we injected could only confirm that an `if`
    # compares two integers correctly, not that the ladder above it exists.
    attempt = job_try(ctx)
    # For the alert only, and only when the payload was too broken to parse. Ids.
    execution_hint = str(payload.get("execution_id") or "unknown")
    try:
        engine_name, execution_id, inbox_row_id = _ingest_target(payload)
        outcome = await _ingest_stages(engine_name, execution_id, inbox_row_id, payload)
        # Our own loop says this once for each change to a call's record, so the run that
        # answered for it may have read the record before the change (a late part of a call
        # put through to a person), and nothing else asks again.
        if (
            outcome == PIPELINE_DEDUPED
            and payload.get("source") == VOICE_CALL_SOURCE
            and attempt < WORKER_MAX_TRIES
        ):
            raise Retry(defer=ladder_delay_s(RETRY_BACKOFF_S, attempt))
        return outcome
    except Retry:
        # A stage that already chose its own ladder. Re-deciding it here would overwrite
        # the delay it picked and hide which stage asked.
        raise
    except Exception as exc:
        await _abandon_ingest(
            inbox_row_id=payload.get("inbox_row_id"),
            exc=exc,
            attempt=attempt,
            execution_id=execution_hint,
        )


async def _ingest_stages(
    engine_name: str, execution_id: str, inbox_row_id: Any, payload: dict[str, Any]
) -> str:
    """Fetch the truth, resolve the tenant, upsert the call, hand off. No failure policy
    of its own — see `ingest_engine_event`, which owns the one both jobs share.

    `payload` is still passed whole for the ONE thing the snapshot cannot supply: the
    webhook's `engine_agent_ref`, which is the fallback when the engine's own record
    omits it.
    """
    engine = get_engine()
    snapshot = await execution_truth(
        engine, execution_id, payload.get("delivery"), listed=payload.get("listed")
    )

    # The snapshot's ref wins over the webhook's: the fetch is the truth (D-31), and
    # the poller path has no webhook payload at all.
    agent_ref = snapshot.engine_agent_ref or payload.get("engine_agent_ref")
    resolved = await _route_of_call(engine_name, agent_ref, snapshot)
    if resolved is None:
        # One of our own forwarding-test legs (D-746): its agent is ours, not a client's,
        # and the test's settlement reads the leg back from the platform itself.
        async with untenanted_session() as session:
            own_leg = await is_forwarding_leg(session, snapshot.engine_call_id)
        if own_leg:
            if inbox_row_id:
                async with untenanted_session() as session:
                    await mark_inbox_processed(session, row_id=UUID(str(inbox_row_id)))
            return "forwarding_test_leg"
        # Somebody ringing one of our test numbers back, answered by our own agent: no
        # client's call, so nobody is billed and nothing is filed.
        if await answered_by_platform_line(engine_name, agent_ref):
            if inbox_row_id:
                async with untenanted_session() as session:
                    await mark_inbox_processed(session, row_id=UUID(str(inbox_row_id)))
            return "platform_line_call"
        # An event for an agent we do not know: never invent a tenant, never drop it
        # silently. This is how a mis-provisioned agent gets noticed on day one.
        #
        # TWO SILENCES, TWO JOBS (D-189). A ref that was never mapped is a
        # mis-provisioned agent. A ref whose routing was WITHDRAWN is an offboarded
        # client whose number is still pointed at the voice platform, and somebody has
        # to release it with the telephony provider — a fact nothing else in the system
        # can discover, because the only symptom is a stranger ringing the old number.
        # Both stop the ingest; only one of them is fixed by looking at a publish.
        async with untenanted_session() as session:
            withdrawn_for = await _withdrawn_route_tenant(session, engine_name, agent_ref)
        if withdrawn_for is not None:
            alert(
                "WORKER_TERMINAL",
                "engine_agent_route_withdrawn",
                detail=(
                    f"engine={engine_name}; this account's routing was withdrawn "
                    "(offboarding/erasure) and its number is still live — release it "
                    "with the telephony provider and remove the agent at the engine"
                ),
                tenant_id=str(withdrawn_for),
                execution_id=execution_id,
            )
        else:
            alert(
                "WORKER_TERMINAL",
                "engine_agent_unmapped",
                detail=f"engine={engine_name}",
                execution_id=execution_id,
            )
        if inbox_row_id:
            async with untenanted_session() as session:
                await mark_inbox_failed(
                    session, row_id=UUID(str(inbox_row_id)), error="agent ref not mapped"
                )
        return "unmapped"

    tenant_id, agent_id = resolved
    call_id = await _upsert_call(
        tenant_id, agent_id, snapshot, agent_ref, placed_as=placed_call_id(engine, snapshot)
    )
    if snapshot.problem is not None:
        await record_call_problem(
            tenant_id,
            agent_id,
            engine_call_id=snapshot.engine_call_id,
            kind=snapshot.problem,
            at=snapshot.ended_at,
        )

    # WHEN THE RECORD IS READY: the engine settles its execution record after disconnect,
    # so terminal is not ready and `billable_ready` is (D-31).
    if snapshot.billable_ready:
        # A failure here reaches `_abandon_ingest` through the caller, which marks the
        # row failed while it is still `enqueued` rather than `processed` — so the key
        # goes back to `claim_inbox_event`'s CAS and the retry re-drives the whole job.
        # The reverse order — closing the row first — turned this same failure into a
        # permanently deduped webhook with no pipeline behind it.
        queued = await enqueue(
            POSTCALL_JOB,
            {
                "tenant_id": str(tenant_id),
                "call_id": str(call_id),
                "engine": engine_name,
                "execution_id": execution_id,
                # A signed delivery travels on, still sealed: for a call the engine will not
                # serve by id it is the only record (`engine_delivery`).
                **{key: payload[key] for key in ("delivery", "listed") if payload.get(key)},
            },
            # Keyed on the call alone, so two runs of one call never overlap. A run that
            # has FINISHED keeps no result (`settings.RESULT_WINDOW_S`), so a later, fuller
            # delivery or a re-drive is queued again rather than swallowed (D-848). A run
            # still queued or in flight answers for this delivery: it reads the engine's
            # whole record and waits for the transcript of an answered call.
            job_id=job_id_for(POSTCALL_JOB, str(call_id)),
        )
        outcome = "pipeline_enqueued" if queued else PIPELINE_DEDUPED
    else:
        outcome = f"awaiting_completion:{snapshot.raw_status}"

    # LAST: everything this job owed is queued, so the event may now be closed.
    if inbox_row_id:
        async with untenanted_session() as session:
            await mark_inbox_processed(session, row_id=UUID(str(inbox_row_id)))
    return outcome


async def _upsert_call(
    tenant_id: UUID,
    agent_id: UUID,
    snapshot: ExecutionSnapshot,
    engine_agent_ref: str | None,
    *,
    placed_as: UUID | None = None,
) -> UUID:
    """Idempotent by `engine_call_id`. Status only ever moves forward: a late `ringing`
    webhook arriving after `completed` must not un-complete a finished call.

    `placed_as` is our `calls.id` the engine echoes on a call we placed
    (`engine_delivery.placed_call_id`)."""
    with span("pipeline.call_upsert", tenant_id=str(tenant_id), agent_id=str(agent_id)) as stage:
        resolved = await _upsert_call_row(
            tenant_id, agent_id, snapshot, engine_agent_ref, placed_as=placed_as
        )
        set_span_attributes(stage, call_id=str(resolved))
    return resolved


#: The existing row (`calls`, in the upsert's conflict arm) is one an erasure has reached:
#: its caller's (`erased_subject_ref`) or its whole engagement's (`tenant_erasure_requests`,
#: `recording_watch`'s predicate). Both erasures clear the phone columns, and the upsert's
#: fill-the-gap `COALESCE` would otherwise write the number back from a late webhook or a
#: poller re-read (D-812). The erasure's own re-file for late records
#: (`deletion.refile_erasure_for_late_records`) reads the snapshot, not this row.
_ERASED_CALL_SQL: Final = (
    "(calls.erased_subject_ref IS NOT NULL OR EXISTS (SELECT 1 FROM tenant_erasure_requests e "
    "WHERE e.tenant_id = calls.tenant_id))"
)


#: The number an inbound call rang, when the engine does not name it, so the call's own record
#: holds only the caller. The number the
#: answering agent holds is that number when the agent holds exactly one; with two or more
#: (or none) any pick would be a guess, so the column stays NULL and readers that need it
#: say so (`billing/engine_minutes._on_brought_number`). It is the agent's number when the
#: row is first written, which a late re-read after a number was moved can get wrong.
_INBOUND_NUMBER_SQL: Final = (
    "CASE WHEN CAST(:inbound AS boolean) THEN (SELECT min(n.e164) FROM phone_numbers n "
    "WHERE n.tenant_id = :tid AND n.agent_id = :aid AND n.released_at IS NULL "
    "HAVING count(*) = 1) END"
)


#: A dial whose answer we lost (`agents.service.dispatch_call`: a timeout or a 502 after
#: the vendor placed the call) leaves its intent row under our placeholder id. The engine
#: echoes our `calls.id` on the call, so the first event about it stamps the vendor's id
#: onto that row, which the INSERT below then updates. Without it the call got a second,
#: unlinked row (no lead, no campaign contact, none of the in-call actions
#: `worker/engine_actions.call_locator` filed under the intent row), and the intent row sat
#: `queued` for ever, holding an outbound line until `ENGINE_LINE_HORIZON`. Same guard as
#: `agents.service._confirm_dial`, which races it to the same value.
#:
#: A row the lost-dial sweep already closed `failed` / `dial_lost` is reopened to `queued`
#: here: the engine holding a call under our reference proves it was placed, so "nobody was
#: rung" no longer holds. Left closed, the upsert's terminal guard would keep a `missed`
#: call as `dial_lost`, and a `completed` one (metered and charged) would still read "did
#: not go through" and fall outside the paid test-call count (`paid_test_calls`).
_ADOPT_UNCONFIRMED_DIAL_SQL: Final = (
    "UPDATE calls SET engine_call_id = :ecid, updated_at = now(), "
    "  status = CASE WHEN not_placed_reason = 'dial_lost' THEN 'queued' ELSE status END, "
    "  not_placed_reason = CASE WHEN not_placed_reason = 'dial_lost' THEN NULL "
    "    ELSE not_placed_reason END "
    "WHERE id = :placed AND direction = 'outbound' AND engine_call_id = :local "
    "AND NOT EXISTS (SELECT 1 FROM calls o WHERE o.engine_call_id = :ecid)"
)


def _left_unspoken_to(snapshot: ExecutionSnapshot) -> bool:
    """The person hung up on our own loop before the agent had said a word."""
    ending = snapshot.ending
    return ending is not None and ending.how == "caller_hung_up" and ending.agent_spoke is False


async def _upsert_call_row(
    tenant_id: UUID,
    agent_id: UUID,
    snapshot: ExecutionSnapshot,
    engine_agent_ref: str | None,
    *,
    placed_as: UUID | None = None,
) -> UUID:
    direction = snapshot.direction
    call_id = uuid7()
    quality_json = snapshot.quality.model_dump_json() if snapshot.quality else None
    async with tenant_session(tenant_id) as session:
        if placed_as is not None and direction == "outbound":
            adopted = await session.execute(
                text(_ADOPT_UNCONFIRMED_DIAL_SQL),
                {
                    "ecid": snapshot.engine_call_id,
                    "placed": placed_as,
                    "local": unconfirmed_engine_call_id(placed_as),
                },
            )
            if rowcount_of(adopted):
                log.warning(
                    "unconfirmed_dial_adopted",
                    extra={"call_id": str(placed_as), "execution_id": snapshot.engine_call_id},
                )
        row = (
            await session.execute(
                text(
                    "INSERT INTO calls (id, tenant_id, agent_id, engine_call_id, direction, "
                    "from_e164, to_e164, status, started_at, ended_at, duration_s, "
                    "engine_quality, forwarded_to_phone, not_placed_reason, voice_settings, "
                    "ended_before_agent, "
                    "created_at, updated_at) VALUES (:id, :tid, :aid, :ecid, :dir, :from_e, "
                    f"COALESCE(CAST(:to_e AS text), {_INBOUND_NUMBER_SQL}), :status, :started, "
                    ":ended, :dur, CAST(:quality AS jsonb), :forwarded, :not_placed, "
                    # What the call ran on (D-896): the agent's published settings when the
                    # row is first written, kept by every later write.
                    "(SELECT a.voice_settings FROM agents a WHERE a.id = :aid), :before_agent, "
                    "now(), now()) "
                    "ON CONFLICT (engine_call_id) DO UPDATE SET "
                    # A snapshot whose engine stated no status keeps the row's: its
                    # `failed` is a default, not an outcome.
                    "  status = CASE WHEN :stated THEN EXCLUDED.status ELSE calls.status END, "
                    # A party the first event did not carry is filled by a later one;
                    # one already recorded is never replaced, and one an erasure
                    # cleared is never filled again (`_ERASED_CALL_SQL`).
                    f"  from_e164 = CASE WHEN {_ERASED_CALL_SQL} THEN calls.from_e164 "
                    "    ELSE COALESCE(calls.from_e164, EXCLUDED.from_e164) END, "
                    f"  to_e164 = CASE WHEN {_ERASED_CALL_SQL} THEN calls.to_e164 "
                    "    ELSE COALESCE(calls.to_e164, EXCLUDED.to_e164) END, "
                    # A dial nobody was rung by never started, whatever an earlier word of it
                    # said: every chart and answer rate counts calls by this column.
                    "  started_at = CASE WHEN EXCLUDED.not_placed_reason IS NOT NULL THEN NULL "
                    "    ELSE COALESCE(calls.started_at, EXCLUDED.started_at) END, "
                    "  ended_at = COALESCE(EXCLUDED.ended_at, calls.ended_at), "
                    "  duration_s = COALESCE(EXCLUDED.duration_s, calls.duration_s), "
                    # `call.completed` can carry no figures where `call.analysed` does.
                    "  engine_quality = COALESCE(EXCLUDED.engine_quality, calls.engine_quality), "
                    # An event that does not name the forward does not unmark it.
                    "  forwarded_to_phone = "
                    "    calls.forwarded_to_phone OR EXCLUDED.forwarded_to_phone, "
                    "  not_placed_reason = "
                    "    COALESCE(EXCLUDED.not_placed_reason, calls.not_placed_reason), "
                    "  voice_settings = COALESCE(calls.voice_settings, EXCLUDED.voice_settings), "
                    "  ended_before_agent = "
                    "    COALESCE(EXCLUDED.ended_before_agent, calls.ended_before_agent), "
                    "  updated_at = now() "
                    # THE CONSTANT, NOT A RETYPED COPY OF ITS FIVE MEMBERS. This clause
                    # is what stops a late `ringing` webhook un-completing a finished
                    # call, and it spelled the terminal set as a SQL literal while
                    # `TERMINAL_STATUSES` was already imported at the top of this file
                    # and bound as `:terminal` by `_OUTSTANDING_CALLS_SQL` and
                    # `reconcile_outstanding_calls`. A sixth terminal status added to
                    # `whyb_shared.events` would have been terminal to those two and
                    # NOT to this one — so a stale webhook could reopen it, silently, on
                    # the one statement that owns the call row's status.
                    "WHERE calls.status <> ALL(:terminal) OR EXCLUDED.status = 'completed' "
                    "RETURNING id"
                ),
                {
                    "id": call_id,
                    "tid": tenant_id,
                    "aid": agent_id,
                    "ecid": snapshot.engine_call_id,
                    "dir": direction,
                    "inbound": direction == "inbound",
                    # CANONICAL, not the vendor's spelling — `_party_e164` says why
                    # these two columns are keys and not free text.
                    "from_e": _party_e164(snapshot.from_e164),
                    "to_e": _party_e164(snapshot.to_e164),
                    "status": snapshot.status,
                    "stated": snapshot.raw_status not in (None, UNSTATED_STATUS),
                    "started": None if snapshot.not_placed_reason else snapshot.started_at,
                    "ended": snapshot.ended_at,
                    "dur": snapshot.duration_s,
                    "quality": quality_json,
                    "forwarded": snapshot.forwarded,
                    "not_placed": snapshot.not_placed_reason,
                    # D-987: the platform's `hangup` `before_agent`, the caller leaving in
                    # the silence before the agent spoke; None until a billing block is read.
                    # A call no agent of ours ever took is a failed one, not a caller who left.
                    "before_agent": (snapshot.billing.carrier_only and snapshot.status != "failed")
                    or _left_unspoken_to(snapshot)
                    if snapshot.billing is not None
                    else None,
                    "terminal": sorted(TERMINAL_STATUSES),
                },
            )
        ).first()
        if row is None:
            # The conflict's WHERE clause refused the update (terminal row already
            # there): read the existing id rather than treating it as an error.
            row = (
                await session.execute(
                    text("SELECT id FROM calls WHERE engine_call_id = :ecid"),
                    {"ecid": snapshot.engine_call_id},
                )
            ).first()
            if row is None:  # pragma: no cover — only reachable on a concurrent delete
                raise RuntimeError("call row vanished during upsert")
        resolved_id = UUID(str(row[0]))
        await keep_speech_stops(session, call_id=resolved_id, stops=snapshot.speech_stops)
        if snapshot.ending is not None:
            await session.execute(
                text("UPDATE calls SET ending = CAST(:ending AS jsonb) WHERE id = :id"),
                {"id": resolved_id, "ending": snapshot.ending.model_dump_json()},
            )
        await _record_arm_the_engine_ran(
            session, tenant_id=tenant_id, call_id=resolved_id, engine_agent_ref=engine_agent_ref
        )
        if engine_agent_ref:
            # The inbound line whose engine agent took the call (D-997), from the route,
            # which keeps a line's earlier refs after a publish recreated it.
            await session.execute(
                text(_STAMP_LINE_SQL),
                {"cid": resolved_id, "ref": engine_agent_ref, "tid": tenant_id},
            )
            # And the campaign whose own engine agent placed it (D-1003), for a call the
            # dispatcher did not link itself (a call-back it promised, a link that did not
            # land). Never a test call, which is kept out of the campaign's results.
            await session.execute(
                text(_STAMP_CAMPAIGN_SQL),
                {"cid": resolved_id, "ref": engine_agent_ref, "tid": tenant_id},
            )
    return resolved_id


_STAMP_LINE_SQL: Final = (
    "UPDATE calls SET inbound_line_id = r.inbound_line_id FROM engine_agent_routes r "
    "WHERE calls.id = :cid AND calls.inbound_line_id IS NULL AND r.engine_agent_ref = :ref "
    "AND r.tenant_id = :tid AND r.inbound_line_id IS NOT NULL"
)
_STAMP_CAMPAIGN_SQL: Final = (
    "UPDATE calls SET campaign_id = r.campaign_id FROM engine_agent_routes r "
    "WHERE calls.id = :cid AND calls.campaign_id IS NULL AND r.engine_agent_ref = :ref "
    "AND r.tenant_id = :tid AND r.campaign_id IS NOT NULL "
    "AND NOT calls.trial_call AND NOT calls.paid_test_call"
)


async def _record_arm_the_engine_ran(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    call_id: UUID,
    engine_agent_ref: str | None,
) -> None:
    """Attribute this call to a script arm IF the engine says an arm's agent ran it.

    A/B ATTRIBUTION FOR CALLS WE DID NOT PLACE (ROADMAP M3)
    --------------------------------------------------------
    `agents/service.py::dispatch_call` attributes an OUTBOUND call by drawing a bucket
    before it dials. Nothing draws anything here, and nothing may: by the time this row
    exists the call is over, the caller has already heard a script, and picking an arm
    now would name one they never heard. That is not attribution, it is fabrication, and
    it would be invisible in the data — which is why the rule below is a rule about
    FACTS and not about buckets.

    The fact available is the one the engine reports: `ExecutionSnapshot.
    engine_agent_ref` names the agent object that ran the call, and `publish_variant`
    gives every arm its own engine agent with its own ref. So:

    * ref names an ARM  → that call ran that arm, provably. Record it.
    * ref names the AGENT → the call ran the agent's live script, which is neither arm.
      Record nothing. For an inbound call to the client's DID this is the ordinary case
      (FLOWS §3: the number answers with the agent), and it is why an inbound-only
      experiment is still refused in `agents/experiments.py` — see its docstring.

    It runs for both directions on purpose. On outbound it repairs a real gap rather
    than duplicating `dispatch_call`: that function records only when its own INSERT
    wins, so an engine webhook that beat our commit and created the `calls` row first
    left an arm-dialled call carrying no arm at all. Both writers go through
    `assignment.record`, whose `ON CONFLICT (call_id) DO NOTHING` means the first fact
    written stands and no call can ever change arms.

    Same transaction as the `calls` row by construction — the caller's session.
    """
    if not engine_agent_ref:
        return
    arm = await assignment.arm_of_engine_ref(session, engine_agent_ref=engine_agent_ref)
    if arm is None:
        return
    await assignment.record(session, tenant_id=tenant_id, call_id=call_id, assignment=arm)


# --- job 2: the pipeline ------------------------------------------------------


def _post_call_target(payload: dict[str, Any]) -> tuple[UUID, UUID, str]:
    """The three ids this job runs on, or a PERMANENT failure.

    A malformed job payload is fixed for the life of the job: three parses of the same
    dict fail three identical times, thirty seconds and two minutes apart. Raising it as
    a `validation` ProblemError is how it says so — `_is_transient` reads the kind, so
    this needs no second retry policy of its own (the ingest job's split is the whole
    policy for both jobs).

    Ids only in the message, never the payload (hard rule 6): the job payload is ours,
    but "log the thing that broke" is exactly how a transcript ends up in a log line the
    day someone adds a field to it.
    """
    try:
        return (
            UUID(str(payload["tenant_id"])),
            UUID(str(payload["call_id"])),
            str(payload["execution_id"]),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise ProblemError(
            kind="validation",
            code="post_call_payload_invalid",
            title="Unusable post-call job payload",
            detail="The post-call job was enqueued without a usable tenant, call or execution id.",
        ) from exc


async def _abandon_post_call(
    *, exc: Exception, attempt: int, call_id: str, execution_id: str
) -> NoReturn:
    """Ask for a retry, or stop loudly. The pipeline's half of `_abandon_ingest`.

    **`arq.Retry`, not a bare `raise`** — arq 0.28 retries a job only for `Retry`,
    `RetryJob` or `CancelledError`; every other exception sets `finish=True` and the job
    leaves the queue after ONE attempt (`arq/worker.py::run_job`, the `else` branch at
    the end of its handler — read at 0.28.0, and `WorkerSettings.max_tries` says the same
    thing). Everything outside the recording copy raised plainly here, so `max_tries = 3`
    was decorative for this job: one database blip mid-pipeline dropped extraction, the
    lead upsert, metering and the hot-lead alert to manual replay, and the reconciliation
    poller could not pick it up either, because its probe asked only whether the call row
    was `completed`. `_pipeline_settled` now asks whether the ARTEFACTS are there, so a
    call this ladder gives up on is one the poller re-drives — the ladder is the fast
    recovery and the poller is the guarantee, rather than the ladder being the only one.

    The retry is safe to take because every stage is re-runnable and, specifically,
    because the two irreversible ones refuse a second write: `_meter` returns early when
    `usage_events` already holds a row for the call — under `lock_call_writes`, so that
    check is a claim rather than a hope — and `charge_for_call` dedupes on `ref = call_id`
    under the per-tenant credit lock. `pipeline_audit_test` proves that against a failure
    injected AFTER metering rather than asserting it.

    Terminal is LOUD. A permanent failure here is a call whose lead never arrives, and
    the 2-minute SLO means nobody is coming to look unless something says so.
    """
    if _is_transient(exc) and attempt < WORKER_MAX_TRIES:
        raise Retry(defer=ladder_delay_s(RETRY_BACKOFF_S, attempt)) from exc
    alert(
        "WORKER_TERMINAL",
        "post_call_abandoned",
        detail=_abandon_detail(exc, attempt),
        call_id=call_id,
        execution_id=execution_id,
    )
    raise exc


@on_the_jobs_engine
async def run_post_call_pipeline(ctx: dict[str, Any], payload: dict[str, Any]) -> str:
    """The heavy half, behind the retry ladder `WorkerSettings.max_tries` promises.

    The stages live in `_post_call_stages`; this wrapper exists only to own the failure
    policy, so no stage has to remember one and none of them can quietly opt out.
    """
    # arq's number, never ours — the same reason `ingest_engine_event` reads it here.
    attempt = job_try(ctx)
    # For the alert only, and only when the payload was too broken to parse. Ids.
    call_hint = str(payload.get("call_id") or "unknown")
    execution_hint = str(payload.get("execution_id") or "unknown")
    try:
        tenant_id, call_id, execution_id = _post_call_target(payload)
        return await _post_call_stages(
            tenant_id,
            call_id,
            execution_id,
            delivery=payload.get("delivery"),
            listed=payload.get("listed"),
            attempt=attempt,
        )
    except Retry:
        # A stage that already chose its own ladder — `StorageUnavailableError` is an
        # `arq.Retry` subclass with its own defer. Re-deciding it here would overwrite
        # the delay it picked and hide which stage asked.
        raise
    except Exception as exc:
        await _abandon_post_call(
            exc=exc, attempt=attempt, call_id=call_hint, execution_id=execution_hint
        )


#: Which recording of a call, and which column holds OUR key for it once it is copied.
#:
#: **A TABLE RATHER THAN A SECOND FUNCTION** (D-533). A call that was handed to a person
#: has two recordings, and the second one needs exactly what the first needs: the same
#: fetch with the same address vetting and the same byte cap, the same "have we already
#: copied it" guard, the same bucket and prefix, the same retention clock and the same
#: erasure. Everything that could differ is in this table; everything else is one function
#: below. A `_copy_transfer_recording_once` beside it would have been the D-103 defect on
#: the one path where being wrong loses a caller's voice.
_RECORDING_LEGS: Final[tuple[tuple[storage.RecordingLeg, str], ...]] = (
    ("call", "recording_url"),
    ("transfer", "transfer_recording_url"),
)


async def _copy_recordings(tenant_id: UUID, call_id: UUID, snapshot: ExecutionSnapshot) -> str:
    """Both of this call's recordings, each copied at most once. One outcome per leg.

    THE SECOND LEG EXISTS ONLY WHEN A CALLER WAS HANDED TO A PERSON, which is why its
    absence is `none_offered` and not a failure: `snapshot.handoff` is None on every call
    the AI handled alone.

    **EACH LEG FAILS ON ITS OWN.** A `StorageUnavailableError` on either raises and the
    whole job retries, which is right — a lost recording is unrecoverable — but the
    already-copied guard means the retry does not re-fetch the leg that succeeded. Order is
    first leg then second, deliberately: the AI half is the one every call has and the one
    the 90-day floor is written about, so a partial success keeps the more important half.

    **WHAT THE SECOND LEG COSTS, SAID PLAINLY RATHER THAN LEFT TO BE DISCOVERED (D-533).**
    It is object storage we pay for and **it is not metered** — and neither is the first
    leg's: there is no storage unit type in `billing/models.CLIENT_BILLED_UNIT_TYPES` and
    never has been, because recording storage is a fixed platform overhead bounded by the
    `recordings/` lifecycle ceiling rather than a per-call vendor charge, which is what hard
    rule 7's `unit_cost_paid` is about. So this change does not introduce an unmetered cost
    class; it roughly DOUBLES an existing one, on escalated calls only. The ceiling is real
    and computable: one object is capped at `storage.MAX_RECORDING_BYTES`
    (`CALL_CAP_MAX_S * 32_000`), so a handed-over call is bounded by twice that. The
    vendor's OWN charge for the transferred leg is a different and still-open question —
    `handoff_attempts.leg_cost_reported` and OPERATIONS §2 gate 46c.
    """
    # An engine that serves its own recording names the address and the rules for fetching
    # it; for that engine the snapshot's link is not used, because a call settled from the
    # call list carries none. It may do the same for the leg a person took. A leg the engine
    # does not describe is fetched from the snapshot's link.
    engine = get_engine()
    describers = {
        "call": getattr(engine, "recording_source", None),
        "transfer": getattr(engine, "transfer_recording_source", None),
    }
    outcomes: list[str] = []
    for leg, column in _RECORDING_LEGS:
        describe = describers[leg]
        if callable(describe):
            engine_source: EngineRecordingSource | None = describe(snapshot)
            outcomes.append(
                await _copy_recording_once(
                    tenant_id,
                    call_id,
                    source_url=engine_source.url if engine_source else None,
                    leg=leg,
                    column=column,
                    engine_source=engine_source,
                )
            )
            continue
        source = (
            snapshot.recording_url
            if leg == "call"
            else (snapshot.handoff.recording_url if snapshot.handoff is not None else None)
        )
        outcomes.append(
            await _copy_recording_once(
                tenant_id, call_id, source_url=source, leg=leg, column=column
            )
        )
    return "+".join(
        f"{leg}:{outcome}" for (leg, _), outcome in zip(_RECORDING_LEGS, outcomes, strict=True)
    )


async def _copy_recording_once(
    tenant_id: UUID,
    call_id: UUID,
    *,
    source_url: str | None,
    leg: storage.RecordingLeg,
    column: str,
    engine_source: EngineRecordingSource | None = None,
) -> str:
    """Pull ONE of the engine's recordings into our bucket, ONCE per call however many
    times the pipeline runs. Returns what happened, for the stage span.

    **THE GUARD IS THE POINT, AND IT IS ABOUT RE-DRIVES, NOT ABOUT SAVING BANDWIDTH
    (D-148).**
    Every other stage is re-runnable by rewriting a row; this one is re-runnable by
    re-fetching several megabytes from a THIRD PARTY over the network, and a third party
    is the one participant that can refuse. `_pipeline_settled` re-drives a call whose
    EXTRACTION or USAGE is missing — the recording is not even in `_expected_artifacts`
    — and the re-drive starts here, at step 1, because the recording comes first. So a
    vendor link that has since expired turned a repair for a missing lead into a
    `StorageUnavailableError` that failed the whole job, three times, every hour, forever:
    the artefact the poller came to repair was never reached, and the guarantee of record
    silently stopped guaranteeing that call. Skipping the copy we already hold is what
    unblocks it.

    **THE EXPIRY IS NO LONGER HYPOTHETICAL AND THIS PARAGRAPH USED TO SAY IT WAS.** It
    read "Bolna's are direct S3 links with no documented expiry, TRD §5", which was true
    of a URL shape the vendor retired on 1 June 2026 (VERIFIED-DOCS,
    `bolna-findings/mirror/pages/changelog/may-2026.md:87-119`, tagged *Breaking Change*):
    `https://bolna-recordings-india.s3.amazonaws.com/...` stopped working and
    `telephony_data.recording_url` now carries
    `https://api.bolna.ai/recordings/call/{execution-id}`. That endpoint is *"permanent
    and stable"*, but *"the resolved pre-signed link it returns expires after 24 hours —
    do not store or cache it"*.

    WE ALREADY DO THE RIGHT THING, WHICH IS WHY THIS IS A COMMENT AND NOT A FIX: nothing
    here parses, stores or re-uses the vendor URL. We fetch through whatever
    `snapshot.recording_url` says at the moment we hold it — `storage._fetch_recording`
    walks the redirect to the pre-signed link itself (`RECORDING_REDIRECT_LIMIT`), never
    persisting it — and `calls.recording_url` is overwritten with OUR key. The vendor's
    24-hour window therefore only has to outlive one fetch, not one retention period.
    What DOES land on the expiry is a re-drive of a call older than a day, and the guard
    below is exactly what keeps that from re-fetching at all.

    `calls.recording_url` holds OUR object key and nothing else — this stage is its only
    writer and the retention sweep is its only clearer — so a non-null value is proof the
    bytes are ours already. A null after the retention sweep means the audio was
    deliberately destroyed; the poller's 30-minute listing window cannot reach a call that
    old, so this cannot resurrect one that a sweep took. That was equally true before,
    and remains the reason the guard is "have we copied it" rather than "does the engine
    still offer one".

    NO `lock_call_writes` HERE, and the omission is deliberate rather than forgotten.
    This is a check-then-write, which is the shape that lock exists for — but the damage
    that lock prevents is a SECOND, DIFFERENT side effect (a second append-only usage row,
    a second CRM delivery under a fresh id). Two overlapping runs that both miss the guard
    here PUT the same bytes to the same key and write the same value to the same column,
    because `storage.recording_key` is a pure function of (tenant, call) — the cost is one
    wasted fetch, not a duplicate artefact. Taking a per-call lock across a 120-second
    vendor download would be the more expensive mistake: it would serialize the pipeline
    behind the one stage a third party controls.

    Storage failures still raise, and must: a lost recording is unrecoverable and TRAI's
    90-day floor is our obligation, not the vendor's.
    """
    if not source_url:
        return "none_offered"
    # `column` is OURS — it comes from `_RECORDING_LEGS`, a module constant of two literals,
    # and never from a payload or a caller's argument. Named here because an interpolated
    # identifier is the shape a reader has to be able to dismiss in one glance.
    async with tenant_session(tenant_id) as session:
        held = (
            await session.execute(
                text(f"SELECT {column} FROM calls WHERE id = :id AND tenant_id = :tid"),
                {"id": call_id, "tid": tenant_id},
            )
        ).scalar()
    if held:
        return "already_copied"
    try:
        if engine_source is None:
            key = await copy_recording(
                source_url=source_url, tenant_id=tenant_id, call_id=call_id, leg=leg
            )
        elif engine_source.held:
            key = await storage.seen_recording(source_url)
        else:
            key = await copy_recording(
                source_url=source_url,
                tenant_id=tenant_id,
                call_id=call_id,
                leg=leg,
                auth_headers=engine_source.auth_headers,
                auth_hosts=engine_source.auth_hosts,
                rules=engine_source.rules,
            )
    except RecordingUnavailableError as gone:
        # Nothing to copy and nothing a retry would change. A call that was not recorded
        # is an outcome; one the vendor deleted, or pointed somewhere we will not go, is
        # a recording lost against our 90-day obligation, and an operator has to know.
        # The rest of the pipeline still runs: metering and the lead must not wait on it.
        if gone.reason != "not_recorded":
            alert(
                "WORKER_DELIVERY",
                "recording_source_gone",
                detail=f"the engine's recording could not be copied: {gone.reason}",
                call_id=str(call_id),
                leg=leg,
            )
        return gone.reason
    except RecordingNotReadyError:
        # The audio lands about a minute after the call ends; the retry carries the
        # source's own delay. Not an alarm (`recording_copy_failed` is for failures).
        raise
    except StorageUnavailableError as exc:
        # Re-raise so ARQ retries (it is an `arq.Retry` subclass carrying its own defer).
        alert(
            "WORKER_DELIVERY",
            "recording_copy_failed",
            detail=str(exc),
            call_id=str(call_id),
            leg=leg,
        )
        raise
    async with tenant_session(tenant_id) as session:
        stored = (
            await session.execute(
                text(
                    f"UPDATE calls SET {column} = :key, updated_at = now() "
                    f"WHERE id = :id AND tenant_id = :tid AND {column} IS NULL "
                    "RETURNING forwarding_test_id IS NULL"
                ),
                {"key": key, "id": call_id, "tid": tenant_id},
            )
        ).first()
        if stored is not None and stored[0] and leg == "call":
            # Only the run that set the pointer tells the client's CRM, in the same
            # transaction, so a retried copy never announces the recording twice (D-670).
            await integrations.enqueue_event(
                session,
                tenant_id=tenant_id,
                event=integrations.RECORDING_READY_EVENT,
                data={"call_id": str(call_id)},
            )
    return "copied"


async def _archive_engine_document(
    tenant_id: UUID, call_id: UUID, execution_id: str, snapshot: ExecutionSnapshot
) -> str:
    """Keep the engine's OWN answer for this call. Returns what happened, for the span.

    **THE PRODUCER D-126 BUILT THE ERASURE ARM FOR.** `storage.archive_payload`,
    `calls.engine_payload_ref` and `retention._erase_engine_payloads` all shipped with
    nothing writing an object between them, so the erasure guarded a store that could not
    exist and TRD §5's "raw vendor payloads go to object storage refs, never into typed
    columns" described a bucket that was always empty. This is the write that makes the
    other three true.

    **WHAT CROSSES THE BOUNDARY IS BYTES** (hard rule 2). `snapshot.raw_document` is the
    vendor's document sealed by the adapter; this function stores it and cannot read a
    field out of it, which is the whole point of the type. The only vendor-derived thing
    named here is `snapshot.engine`, which is OUR name for the adapter.

    **THE WRITE ORDER IS `archive_payload`'s CONTRACT, not a preference.** The reference is
    committed FIRST and the object PUT second, because `_erase_engine_payloads` gates its
    prefix listing on a call carrying a reference: a reference with no object costs one
    wasted listing, while an object no reference names is a caller's number and transcript
    that no DPDP erasure has any reason to look for. The two transactions below are in that
    order for that reason, and swapping them re-opens D-126 one crash at a time.

    **RE-WRITTEN ON EVERY RE-DRIVE, deliberately, and this is where it differs from
    `_copy_recording_once`.** That stage guards because re-running it costs a multi-megabyte
    fetch from a third party who can refuse; this one costs a local PUT of bytes already in
    hand, and `payload_key` is a pure function of (tenant, call, engine, execution) so the
    re-write lands on the same key rather than accumulating objects. A "have we already
    archived it?" guard would buy that PUT back and cost something worth more: an archive
    lost to one storage blip would be recorded as done forever, since the reference is
    committed before the PUT that failed.

    Never raises. The archive is a debug artifact (`archive_payload` is best-effort by
    design), and failing a client's lead to save one would be the tail wagging the dog. A
    refused PUT is visible in the store's own warning and in this stage's `outcome`.
    """
    if snapshot.raw_document is None:
        # An adapter that carried no document. Conformant only for a listing row, so on
        # this path it is worth an outcome an operator can see rather than a silent skip.
        return "none_offered"
    key = payload_key(
        tenant_id=tenant_id, call_id=call_id, engine=snapshot.engine, execution_id=execution_id
    )
    async with tenant_session(tenant_id) as session:
        recorded = rowcount_of(
            await session.execute(
                text(
                    "UPDATE calls SET engine_payload_ref = :key, updated_at = now() "
                    "WHERE id = :id AND tenant_id = :tid"
                ),
                {"key": key, "id": call_id, "tid": tenant_id},
            )
        )
    if not recorded:
        # NO ROW TOOK THE REFERENCE — the call is gone, or RLS put it out of this tenant's
        # reach. Either way the index the erasure walks by does not exist, so PUTting now
        # would create precisely the object D-126 exists to make impossible: a caller's
        # number and transcript under a prefix no `calls` row will ever point at. The
        # ordering contract is only a contract if the second half is CONDITIONAL on the
        # first half having landed.
        log.warning(
            "engine_document_archive_unreferenced",
            extra={"call_id": str(call_id), "engine": snapshot.engine},
        )
        return "call_row_absent"
    stored = await archive_payload(
        tenant_id=tenant_id,
        call_id=call_id,
        engine=snapshot.engine,
        execution_id=execution_id,
        document=snapshot.raw_document,
    )
    return "archived" if stored is not None else "put_refused"


async def _recording_copy_stage(tenant_id: UUID, call_id: UUID, snapshot: ExecutionSnapshot) -> str:
    with span("pipeline.recording_copy", call_id=str(call_id)) as stage:
        outcome = await _copy_recordings(tenant_id, call_id, snapshot)
        set_span_attributes(stage, outcome=outcome)
    return outcome


async def _settle_side_tasks(tasks: Sequence[asyncio.Task[Any]], *, cancel: bool) -> None:
    """Wait for work started beside the stages before their failure leaves the job.

    A stage's exception is the one arq acts on; the side task's own outcome is not lost
    (its stage alerts on failure, and the re-run's guard picks up whatever it left), so
    it is retrieved here only so asyncio does not log it as never retrieved. On
    cancellation (`job_timeout`, a shutdown) the side task is cancelled too, because a
    copy the job no longer owns would run on with no retry behind it.
    """
    pending = [task for task in tasks if not task.done()]
    if cancel:
        for task in pending:
            task.cancel()
    if pending:
        await asyncio.wait(pending)
    for task in tasks:
        if not task.cancelled():
            task.exception()


async def _post_call_stages(
    tenant_id: UUID,
    call_id: UUID,
    execution_id: str,
    *,
    delivery: Mapping[str, Any] | None = None,
    listed: Mapping[str, Any] | None = None,
    attempt: int | None = None,
) -> str:
    """`attempt` is arq's `job_try`; None (a direct call) settles at once."""
    side_tasks: list[asyncio.Task[Any]] = []
    try:
        return await _run_post_call_stages(
            tenant_id,
            call_id,
            execution_id,
            delivery=delivery,
            listed=listed,
            attempt=attempt,
            side_tasks=side_tasks,
        )
    except BaseException as exc:
        await _settle_side_tasks(side_tasks, cancel=isinstance(exc, asyncio.CancelledError))
        raise


async def _step_facts(
    tenant_id: UUID,
    call_id: UUID,
    snapshot: ExecutionSnapshot,
    spec: ExtractionSchemaSpec,
    business_outcomes: Sequence[BusinessOutcome],
) -> step_truth.StepFacts | None:
    """STEP 3a: where the call got to against its script's steps, BEFORE the extraction, so
    the extraction is asked against it and settled by it before the notes, the summary, the
    lead and the CRM see anything (`workers/step_truth`). None for a call on no script of
    steps or with no words.

    The judge (`workers/step_progress`) adds its reading when the owner has turned Pip on;
    without it, or when it is unavailable, the transcript's own bound still holds.

    A database error propagates for the retry ladder (the reading is stored once and
    reused). Any other judge failure is a defect or an unavailable model and must not cost
    the call its lead: logged with the call id and the exception's class only (hard rule 6)."""
    if not snapshot.transcript:
        return None
    async with tenant_session(tenant_id) as session:
        script = await holder_script(session, call_id)
    if script is None:
        return None
    goal = await _campaign_goal(tenant_id, call_id)
    progress: StepProgress | None = None
    try:
        with span("pipeline.step_progress", call_id=str(call_id)) as stage:
            progress = await step_progress.judge_call_steps(
                tenant_id,
                call_id,
                snapshot.transcript,
                spec,
                goal=goal,
                outcomes=business_outcomes,
            )
            set_span_attributes(
                stage, judged=progress is not None, furthest=(progress and progress.furthest) or 0
            )
    except DBAPIError:
        raise
    except Exception as exc:
        log.warning(
            "pipeline_step_progress_failed",
            extra={"call_id": str(call_id), "error": type(exc).__name__},
        )
    return step_truth.facts_of(script, progress, snapshot.transcript)


async def _owner_insights_stage(
    tenant_id: UUID,
    agent_id: UUID,
    call_id: UUID,
    snapshot: ExecutionSnapshot,
    *,
    direction: str,
) -> None:
    """STEP 5c: the call's knowledge gaps and mistakes, never holding up the lead or meter.

    A database error propagates (the run retries; both writes replace this call's rows). Any
    other exception is a defect in a check: alarmed with the call id and the exception's
    class only (hard rule 6), and the run goes on.
    """
    try:
        # STEP 3c — knowledge gaps: the questions this agent could not answer (D-Knowledge-Gaps).
        # An inline string-match stage like STEP 2b/3b — no model call, no round trip — over the
        # REDACTED turns, so the caller-facing quotes it stores can never carry raw PII (hard
        # rule 6). It reads `redact(turn.text).text`, the same redaction STEP 2 wrote to
        # `transcript_turns.text_redacted`, and never `turn.text`. Exactly-once per call:
        # `record_call_gaps` replaces this call's occurrence rows and recomputes the aggregate,
        # so a re-drive cannot double-count (`apps/api/insights/service.py`), and queues the
        # job that names the topics from the business's context (`workers/gap_topics.py`).
        # Guarded on a transcript existing — a call with none implies no gaps.
        if snapshot.transcript:
            redacted_turns = [
                gap_detection.RedactedTurn(speaker=turn.speaker, text=redact(turn.text).text)
                for turn in snapshot.transcript
            ]
            with span(
                "pipeline.knowledge_gaps", call_id=str(call_id), agent_id=str(agent_id)
            ) as stage:
                gap_count = await gap_service.record_call_gaps(
                    tenant_id=tenant_id,
                    agent_id=agent_id,
                    call_id=call_id,
                    turns=redacted_turns,
                )
                set_span_attributes(stage, gap_count=gap_count)

        # STEP 3c' — mistakes on real calls (D-949): the practice-test turn checks, read on this
        # call, so the same mistake is counted across calls and a fixed one is caught coming
        # back. Kinds and turn indexes only are stored (hard rule 6). Idempotent per call.
        if snapshot.transcript:
            with span(
                "pipeline.call_mistakes", call_id=str(call_id), agent_id=str(agent_id)
            ) as stage:
                languages = await _agent_languages(tenant_id, agent_id)
                # A step left before its outcome, from where the call got to (STEP 3a), and a
                # reply that needed a lookup on a call that made none; the script and facts
                # the call ran on, which where a button is and a step that waits are read with.
                async with tenant_session(tenant_id) as session:
                    progress = await stored_progress(session, call_id)
                    context = await call_mistakes.call_context(
                        session, call_id=call_id, agent_id=agent_id
                    )
                    lookups = await call_mistakes.call_lookup_figures(
                        session,
                        call_id=call_id,
                        agent_id=agent_id,
                        turns=snapshot.transcript,
                        unheard=likely_cut_off(snapshot.transcript),
                        context=context,
                    )
                    rules = owner_rules(pairs_of(await list_pinned(session)))
                found = call_mistakes.mistakes_in(
                    # A thinking line is the client's, said while the model wrote: it is no way
                    # the agent opens its replies.
                    [
                        turn.model_copy(update={"text": without_lines(turn.text, snapshot.fillers)})
                        if turn.speaker == "agent"
                        else turn
                        for turn in snapshot.transcript
                    ],
                    language=languages[0] if languages else "",
                    unheard=likely_cut_off(snapshot.transcript),
                    prior_contact=await _prior_contact(
                        tenant_id,
                        call_id,
                        _party_e164(
                            snapshot.from_e164 if direction == "inbound" else snapshot.to_e164
                        ),
                    ),
                    context=context,
                )
                found.update(call_mistakes.step_mistakes(progress, snapshot.transcript))
                found.update(call_mistakes.lookup_mistakes(lookups))
                # The owner's "Never" rules among the pinned facts (W3.9).
                found.update(call_mistakes.owner_rule_mistakes(snapshot.transcript, rules))
                await call_mistakes.record_call_mistakes(
                    tenant_id=tenant_id,
                    agent_id=agent_id,
                    call_id=call_id,
                    call_started_at=snapshot.started_at or datetime.now(UTC),
                    found=found,
                )
                set_span_attributes(stage, mistake_count=len(found))
    except DBAPIError:
        raise
    except Exception as exc:
        log.exception("pipeline_insights_failed", extra={"call_id": str(call_id)})
        alert(
            "CORE_LOGIC",
            "pipeline_insights_failed",
            detail=f"{type(exc).__name__} on call {call_id}",
        )


async def _run_post_call_stages(
    tenant_id: UUID,
    call_id: UUID,
    execution_id: str,
    *,
    delivery: Mapping[str, Any] | None,
    listed: Mapping[str, Any] | None,
    attempt: int | None,
    side_tasks: list[asyncio.Task[Any]],
) -> str:
    started = time.perf_counter()

    snapshot = await post_call_truth(
        get_engine(),
        tenant_id=tenant_id,
        call_id=call_id,
        execution_id=execution_id,
        delivery=delivery,
        listed=listed,
    )

    # A reading without the transcript (a listing row, a hint) is not evidence that nobody
    # spoke: the turns another run stored are the call's words. Without this, a run that
    # reached extraction after another had stored the turns took the no-words shortcut and
    # wrote "hung up early" on two answered calls of 21 Oct 2026.
    if not snapshot.transcript:
        stored = await _stored_turns(tenant_id, call_id)
        if stored:
            snapshot = snapshot.model_copy(update={"transcript": stored})

    # An answered call whose record has no turns yet is waited for, on the retry ladder,
    # before anything is written: settled now it would read "nothing was said" and its
    # reading would be reused when the turns arrive (D-848). The last try settles what the
    # engine holds and says so.
    if awaiting_transcript(snapshot):
        if attempt is not None and attempt < WORKER_MAX_TRIES:
            log.info(
                "post_call_awaiting_transcript",
                extra={"call_id": str(call_id), "execution_id": execution_id, "attempt": attempt},
            )
            raise Retry(defer=ladder_delay_s(RETRY_BACKOFF_S, attempt))
        alert(
            "WORKER_DELIVERY",
            "engine_call_answered_without_transcript",
            detail=(
                "an answered call with talk time was settled with no transcript: the engine's "
                "record carried none after every try. Its status, minutes and recording are "
                "kept and its summary reads as not written"
            ),
            call_id=str(call_id),
            execution_id=execution_id,
        )

    # A DELIVERED document is archived BEFORE the recording copy: for a call the engine
    # will not serve by id it is the only record, and a recording copy that exhausts its
    # retries must not take the one document a re-drive could rebuild from with it.
    archived_first = delivery is not None
    if archived_first:
        with span("pipeline.engine_document_archive", call_id=str(call_id)) as stage:
            set_span_attributes(
                stage,
                outcome=await _archive_engine_document(tenant_id, call_id, execution_id, snapshot),
            )

    # STEP 1e — a forwarded number (D-746): is this inbound call our forwarding test
    # arriving (its minutes are then ours and it files no lead), or a forwarded call that
    # showed the client's own number instead of the caller's? Before the hand-over's call
    # back (1d), the lead and the meter, which all read the answer off the call row, and before
    # the recording (1), which tells the client's systems of one only for a call of theirs.
    if snapshot.direction == "inbound":
        with span("pipeline.forwarded_line", call_id=str(call_id)) as stage:
            async with tenant_session(tenant_id) as session:
                claim = await claim_inbound_call(
                    session,
                    call_id=call_id,
                    from_e164=_party_e164(snapshot.from_e164),
                    started_at=snapshot.started_at,
                )
            set_span_attributes(
                stage,
                forwarding_test=claim.test_id is not None,
                caller_hidden=claim.caller_hidden,
            )

    # STEP 1 — the recording copy starts first, and runs BESIDE the stages below
    # rather than in front of them. It is the one stage that waits on a third party (up to
    # `storage.RECORDING_FETCH_DEADLINE_S`, or a "not ready yet" deferral of up to five
    # minutes), and nothing up to the CRM fan-out reads what it writes, so in line it held
    # the lead, the meter and the hot-lead alert behind a download; a copy that ran out of
    # tries left the call with no lead at all until the poller's re-drive. It is still
    # awaited before STEP 7, so the CRM event, after-call actions and the erasure re-file
    # see the recording exactly as before, and a failed copy still fails the job onto the
    # ladder. A stage failing meanwhile waits for the copy (`_post_call_stages`), so a later
    # failure can never take the recording with it — the reason it went first.
    recording = asyncio.create_task(_recording_copy_stage(tenant_id, call_id, snapshot))
    side_tasks.append(recording)

    # STEP 1b — the vendor's own document, archived under this call's prefix (D-126).
    # After the recording because the recording is the artefact a third party can take
    # away from us; this one is bytes we already hold.
    if not archived_first:
        with span("pipeline.engine_document_archive", call_id=str(call_id)) as stage:
            set_span_attributes(
                stage,
                outcome=await _archive_engine_document(tenant_id, call_id, execution_id, snapshot),
            )

    # STEP 1d — the HUMAN LEG, if this call had one (D-533). Before the transcript because
    # it is a single indexed lookup that usually finds nothing, and because when it DOES
    # find something the two things it does are time-sensitive in a way transcript work is
    # not: a caller whose handover reached nobody gets a call-back booked here, and the
    # sooner that row exists the sooner the tick can honour it.
    #
    # It takes the snapshot this stage already holds rather than fetching its own — the
    # ending of a handover is a property of the execution record, and a second Get
    # Execution for data already in hand is a vendor round trip nobody needs.
    with span("pipeline.handoff_settle", call_id=str(call_id)) as stage:
        async with tenant_session(tenant_id) as session:
            set_span_attributes(
                stage,
                outcome=await settle_handoff(
                    session, tenant_id=tenant_id, call_id=call_id, snapshot=snapshot
                ),
            )

    # STEP 1f — the per-turn timings (D-902), by their own job: the engine writes them some
    # time after the call, and waiting on them must not hold back anything below.
    if call_timeline.timeline_expected(snapshot):
        await call_timeline.request_call_timeline(
            tenant_id=tenant_id, call_id=call_id, execution_id=snapshot.engine_call_id
        )

    # STEP 2 — transcript + redaction. `text_redacted` is the default view (hard rule 5).
    with span("pipeline.transcript_persist", call_id=str(call_id)) as stage:
        transcript_text = await _persist_transcript(tenant_id, call_id, snapshot)
        set_span_attributes(stage, turn_count=len(snapshot.transcript or []))

    # STEP 2b — an opt-out the caller spoke becomes a suppression, BEFORE extraction.
    #
    # Order is the point: extraction is a model round trip with a 30-second timeout and
    # an ARQ retry behind it, and hard rule 5's deadline ("before the next dispatch
    # tick") is 30 seconds. Suppressing after the slowest stage in the pipeline would
    # spend the entire budget on a step this one does not need.
    #
    # This is the BRACES. The belt is the in-call opt-out action
    # (`worker/in_call_tools.record_opt_out_for`), which fires while the caller is
    # still on the line; this pass runs on every completed call whether or not the model
    # invoked it. `compliance/optout.py` argues why both exist and what each one misses.
    opt_out_signal = detect_opt_out(snapshot.transcript) if snapshot.transcript else None
    with span("pipeline.opt_out", call_id=str(call_id)) as stage:
        outcome = await _maybe_record_opt_out(tenant_id, call_id, snapshot, opt_out_signal)
        set_span_attributes(stage, outcome=outcome)

    # STEP 2e — an in-call WhatsApp opt-in the agent reported (D-784) is checked against
    # what the caller actually said. A string match on turns already in hand, like 2b; an
    # unconfirmed one is audited and alarmed, never silently kept.
    if snapshot.transcript:
        with span("pipeline.spoken_consent", call_id=str(call_id)) as stage:
            async with tenant_session(tenant_id) as session:
                unconfirmed = await check_spoken_consent(
                    session,
                    tenant_id=tenant_id,
                    call_id=call_id,
                    caller_turns=[t.text for t in snapshot.transcript if t.speaker == "caller"],
                )
            set_span_attributes(stage, unconfirmed=unconfirmed)

    # STEP 3 — extraction against the agent's schema.
    (
        spec,
        schema_version,
        agent_id,
        direction,
        disclosure_line,
        recording_notice_line,
    ) = await _load_call_context(tenant_id, call_id)

    # STEP 2c — the evidence that the disclosure was spoken (P3.3). Numbered out of order
    # because that is where it belongs and where it now runs: it is transcript work, it
    # needs the agent row, and `_load_call_context` is the statement that fetches one. A
    # second query before STEP 2b purely to keep the numbers tidy would put a per-call
    # round trip on the critical path for cosmetics.
    #
    # BEFORE extraction rather than after, for `pipeline.opt_out`'s reason: extraction is
    # a model round trip with a 30-second timeout and a retry ladder behind it, and this
    # is a string match. A compliance record that is only written when the LLM answers is
    # a compliance record missing on exactly the calls somebody will ask about.
    woven = await _woven_notices(tenant_id, call_id) if snapshot.transcript else ()
    with span("pipeline.disclosure", call_id=str(call_id)) as stage:
        played = notice_spoken(
            snapshot.transcript or [],
            notice_line=disclosure_line,
            woven=tuple(said.ai for said in woven),
        )
        await _record_disclosure(tenant_id, call_id, played)
        # The VERDICT, never the line and never a turn (hard rule 6).
        set_span_attributes(stage, disclosure_played=("unknown" if played is None else played))

    # STEP 2d — the RECORDING notice, scored separately and filed as an artefact.
    #
    # SEPARATELY, because `calls.disclosure_played` above is the AI sentence and only the
    # AI sentence (D-163, and the SELECT in `_load_call_context` says so): the two notices
    # are two obligations under two regimes with two toggles, and one column cannot answer
    # for both. Reusing that verdict here would have filed a recording artefact on the
    # strength of an AI disclosure — evidence about the wrong sentence.
    with span("pipeline.recording_notice", call_id=str(call_id)) as stage:
        filed = await _record_recording_notice(
            tenant_id,
            call_id,
            snapshot,
            direction=direction,
            notice_line=recording_notice_line,
            woven=tuple(said.recording for said in woven),
        )
        set_span_attributes(stage, recording_notice_filed=filed)

    # A mailbox's greeting is nobody's answer. Read as the person's, "I can't take your call,
    # please call back later" filled the lead's details and moved it to Interested.
    heard = snapshot
    if snapshot.status == "voicemail":
        heard, transcript_text = snapshot.model_copy(update={"transcript": []}), ""
    business_outcomes = await _agent_business_outcomes(tenant_id, agent_id)
    # STEP 3a — where the call got to against its script's steps, before the extraction
    # that must agree with it.
    facts = await _step_facts(tenant_id, call_id, heard, spec, business_outcomes)
    extraction = await _extract_stage(
        tenant_id,
        call_id,
        heard,
        spec=spec,
        agent_id=agent_id,
        transcript_text=transcript_text,
        opt_out_signal=opt_out_signal,
        business_outcomes=business_outcomes,
        direction=direction,
        facts=facts,
    )

    # STEP 3d — what the call came to, in words: the summaries as the engine and the model
    # wrote them, the headline and the next step (founder decisions 4, 5, 12). After
    # extraction because the model's summary is one input; the engine's own summary is the
    # other. What is missing in the other language is STEP 10's job (D-931).
    with span("pipeline.call_reading", call_id=str(call_id)) as stage:
        reading = await _record_reading(tenant_id, call_id, snapshot, extraction, facts=facts)
        set_span_attributes(
            stage, summary_state=reading.state, translation_state=reading.translation_state
        )

    # STEP 3e — the outcome, DERIVED from facts (founder decision 6, `crm/outcomes`). After
    # the hand-over settle (1d) and extraction (3), before the lead (4) whose status rules
    # read it and the CRM fan-out (8) that publishes it.
    with span("pipeline.outcome", call_id=str(call_id)) as stage:
        call_outcome = await _record_outcome(tenant_id, call_id, snapshot)
        # What it came to for THIS business (D-836), beside the fact above, never instead.
        business_outcome = await _record_business_outcome(
            tenant_id, call_id, business_outcomes, learned=call_outcome != "hung_up_early"
        )
        set_span_attributes(
            stage,
            outcome=call_outcome or "unknown",
            business_outcome=business_outcome.key if business_outcome else "none",
        )

    # STEP 4 — lead upsert (+ repeat-caller flag on phone match).
    with span("pipeline.lead_upsert", call_id=str(call_id), agent_id=str(agent_id)) as stage:
        lead_id = await _upsert_lead(
            tenant_id,
            agent_id,
            call_id,
            snapshot,
            direction=direction,
            data=extraction.data if extraction else {},
            schema_version=schema_version,
            outcome=call_outcome,
            reading=extraction if extraction is not None and model_answered(extraction) else None,
            business_move=business_outcome.lead_status if business_outcome else None,
        )
        set_span_attributes(stage, lead_id=str(lead_id) if lead_id else "none")

    # STEP 5 — metering. Append-only, written once per (call, unit).
    if _owes_usage(snapshot):
        with span("pipeline.meter", call_id=str(call_id)) as stage:
            set_span_attributes(stage, usage_row_count=await _meter(tenant_id, call_id, snapshot))

    # STEP 5c — owner insights: knowledge gaps and mistakes on real calls. AFTER the lead and
    # the meter, and isolated, so a defect in a string check (a bad pattern, a turn shape it
    # did not expect) costs those two lists for this call and an alarm, never the call's
    # lead or its `usage_events` (hard rule 7). A database error still raises for the retry
    # ladder; every stage before this one is idempotent, so the re-run finds them done.
    await _owner_insights_stage(tenant_id, agent_id, call_id, heard, direction=direction)

    # STEP 6 — tell everyone who hears about hot leads (the owner and the team addresses),
    # through the OUTBOX so a crash cannot lose it, once per person per channel per call.
    if extraction is not None:
        with span("pipeline.notify_hot_lead", call_id=str(call_id)) as stage:
            outcome = await _maybe_notify_hot_lead(
                tenant_id,
                agent_id,
                lead_id,
                call_id,
                business_outcome,
                connected=snapshot.status == "completed",
                data=extraction.data,
                labels={f.key: f.label for f in spec.fields},
            )
            set_span_attributes(stage, outcome=outcome)

    # The recording copy started at STEP 1 settles here: a copy that failed raises its
    # `Retry` now, after the lead and the meter are in, and the re-run finds both done. On
    # the last try the call goes on without it: the campaign contact, the CRM event and the
    # after-call actions below would otherwise never happen for a call whose audio is late,
    # and `workers/recording_watch` goes on fetching a missing copy for as long as it exists.
    try:
        await recording
    except StorageUnavailableError as exc:
        if attempt is None or attempt < WORKER_MAX_TRIES:
            raise
        log.warning(
            "post_call_without_recording",
            extra={"call_id": str(call_id), "error": type(exc).__name__},
        )

    # STEP 7 — if this call was a campaign dial, the outcome closes the contact or puts
    # it back on the retry ladder (FLOWS §5). Local import: the dispatcher is a worker
    # peer, and a module-level import would drag it into every pipeline run.
    from apps.workers.campaign_dispatch import resolve_campaign_contact

    async with tenant_session(tenant_id) as session:
        # Step 8's `_already_enqueued` is a check-then-write and the delivery id it would
        # duplicate is minted FRESH per fan-out — so two overlapping runs do not send the
        # client a retry they can deduplicate, they send them the same lead twice under
        # two different ids. Taken before the campaign resolution so the whole
        # transaction is one serialized unit rather than two.
        await lock_call_writes(session, call_id)
        await resolve_campaign_contact(
            session,
            tenant_id=tenant_id,
            call_id=call_id,
            call_status=snapshot.status,
            not_placed=snapshot.not_placed_reason,
        )
        # STEP 7b — Follow-ups (D-940): a run waiting on this call moves on, and a
        # "call ended" Follow-up may start. A job, once per call, after the outcome above is
        # stored; never inline here.
        await enqueue_outbox_once(
            session,
            job=FOLLOW_UP_CALL_ENDED_JOB,
            payload={"tenant_id": str(tenant_id), "call_id": str(call_id)},
            dedupe_key=f"follow-up-call-ended:{call_id}",
        )

        # STEP 7c — a call that reached nobody tells the CRM so (D-1049): `call.not_connected`
        # outbound, `call.inbound_missed` inbound. Once per call however often this runs.
        await integration_events.emit_call_ended_unreached(
            session, tenant_id=tenant_id, call_id=call_id, lead_id=lead_id
        )

        # STEP 8 — outbound CRM sync (D-23). Last, and only for a call that actually
        # completed: an outcome the client's CRM can act on is one where the summary and
        # extraction above already exist. Enqueued in this transaction, delivered by the
        # outbox — the same guarantee the notification in step 6 gets.
        #
        # Once per call, not once per pipeline run: the delivery id is minted fresh on
        # each fan-out, so a receiver deduplicating on it cannot collapse two runs of
        # the same call — the client would simply be told twice.
        #
        # "Have we already?" is answered by the CALL ROW, not by scanning the outbox
        # (P6.7). The probe this replaced was `job = :job AND payload @> :matcher` against
        # a table with no index on either and nothing that prunes it — a sequential scan
        # per completed call, taken while holding the lock above, on the 2-minute SLO
        # path. `crm_notified_at` is the same fact on a row this transaction already has,
        # and it is stamped in this transaction so the flag and the outbox rows share one
        # fate. Not `enqueue_outbox_once`: the fan-out writes one row PER SUBSCRIBED
        # ENDPOINT and those are not duplicates of each other.
        completed = call_event_data(
            call_id,
            lead_id=lead_id,
            direction=direction,
            duration_s=snapshot.duration_s,
            outcome=await outcome_to_tell(session, call_id, call_outcome),
            extraction=extraction,
            summary=reading.summary,
            business_outcome=business_outcome,
        )
        # Our own check that a forwarded number reaches the agent is nobody's call (D-746): the
        # client's systems hear nothing of it, and `_pipeline_settled` expects nothing sent.
        theirs = snapshot.status == "completed" and not await _our_forwarding_check(
            session, call_id
        )
        if theirs:
            # The whole record can come after the one this call was first settled from (a late
            # part of a call put through to a person), and read differently.
            await integrations.enqueue_call_update(session, tenant_id=tenant_id, data=completed)
        if theirs and not await _crm_already_notified(session, call_id):
            written = await integrations.enqueue_event(
                session,
                tenant_id=tenant_id,
                event=integrations.CALL_COMPLETED_EVENT,
                data=completed,
            )
            # Only when a row was actually written. A tenant with no subscribed endpoint
            # gets zero rows from a perfectly healthy pipeline, and stamping anyway would
            # record "we told the client" about a client we told nothing — the flag would
            # then be a worse answer than the outbox scan it replaced. Left NULL, the next
            # run re-asks, which is now a column read on a row already in hand; and
            # `_expected_artifacts` is what stops the poller re-driving a call that was
            # never owed a fan-out.
            if written:
                await _mark_crm_notified(session, call_id)

            # STEP 8b — the client's AFTER-call actions (D-700): once per call, through the
            # outbox, so a thank-you WhatsApp or a CRM record is neither lost to a crash nor
            # sent twice by an overlapping run. Only for a call that completed, like step 8.
            await enqueue_outbox_once(
                session,
                job=AFTER_CALL_ACTIONS_JOB,
                payload={"tenant_id": str(tenant_id), "call_id": str(call_id)},
                dedupe_key=f"after_call_actions:{call_id}",
            )
            # STEP 8c — "save our number" to a caller who booked, when the client switched
            # it on (D-746). Once per call here; once per caller in the job.
            await queue_if_booked(session, tenant_id=tenant_id, call_id=call_id)

        # STEP 9 — the DPDP obligation this run may have just broken (D-310).
        #
        # Everything above wrote personal data for this call. If a data principal's
        # erasure COMPLETED while this call was already under way, the certificate their
        # client handed on is now false: the transcript, the extraction, the summary, the
        # recording, the archived vendor document and the `leads` row are all back. The
        # erasure could not have reached forward, and nothing else in this pipeline knows
        # the request exists — so the check belongs here, after the last write rather
        # than before the first, because only a run that is finished can say what it left
        # behind.
        #
        # It re-FILES rather than erasing inline: `compliance/deletion.py` argues why (one
        # erase mechanism, and a second certificate is what the person is owed). In this
        # transaction so the row and its outbox job commit with the pipeline's own work.
        await refile_erasure_for_late_records(
            session,
            tenant_id=tenant_id,
            call_id=call_id,
            phones=(
                snapshot.from_e164,
                snapshot.to_e164,
                # The number the caller gave, on a forwarded call that showed the business's.
                await number_to_ring(
                    session, call_id, None, extraction.data if extraction is not None else {}
                ),
            ),
        )

        # STEP 10 — the language pass, LAST (D-931, founder 29 Oct 2026): English for the
        # turns and whichever summary the call lacks, by its own job. Everything a client
        # waits on (the lead, the outcome, the minutes, the alerts, `call.completed`) is
        # committed above without it. In this transaction, so the job cannot start before
        # `crm_notified_at` says whether `call.completed` went out, which is how it decides
        # to send `call.updated` when it fills in a summary that went out blank.
        await queue_language_pass(session, tenant_id=tenant_id, call_id=call_id, reading=reading)

    lag = time.perf_counter() - started
    record_pipeline_lag(lag, stage="post_call")
    # The SAME number, on the trace. `record_pipeline_lag` is the SLO metric — it fires
    # on 100% of calls and it is what says the 2-minute budget was missed; the trace is
    # sampled at 10% and it is what says where the time went. Without this attribute
    # they are two systems with no join: an operator holding a breached metric has no
    # way to ask the trace backend for the traces belonging to breaches. Written on the
    # `traced_job` span rather than a child, because it measures the whole job.
    set_span_attributes(_job_span(), pipeline_lag_ms=round(lag * 1000, 1), call_id=str(call_id))
    log.info("pipeline_complete", extra={"call_id": str(call_id), "duration_s": round(lag, 2)})
    return "ok"


async def queue_what_waited(session: AsyncSession, *, tenant_id: UUID, call_id: UUID) -> None:
    """What the pipeline does once from a call's reading, for a call read only now or never:
    its after-call actions, the Follow-ups its result starts and the "save our number" message
    of a booking. Each is kept to once by its own record."""
    await enqueue_outbox_once(
        session,
        job=AFTER_CALL_ACTIONS_JOB,
        payload={"tenant_id": str(tenant_id), "call_id": str(call_id), "read": True},
        dedupe_key=f"after_call_actions:{call_id}:read",
    )
    await enqueue_outbox_once(
        session,
        job=FOLLOW_UP_CALL_ENDED_JOB,
        payload={"tenant_id": str(tenant_id), "call_id": str(call_id)},
        dedupe_key=f"follow-up-call-ended:{call_id}:read",
    )
    await queue_if_booked(session, tenant_id=tenant_id, call_id=call_id)


async def _extract_stage(
    tenant_id: UUID,
    call_id: UUID,
    snapshot: ExecutionSnapshot,
    *,
    spec: ExtractionSchemaSpec,
    agent_id: UUID,
    transcript_text: str,
    opt_out_signal: OptOutSignal | None,
    business_outcomes: list[BusinessOutcome],
    direction: str | None = None,
    reasoning_off: bool = False,
    reuse: bool = True,
    facts: step_truth.StepFacts | None = None,
) -> ExtractionOutput | None:
    """STEP 3 and 3b: read the call against the agent's schema, mark its key moments and
    store both. Shared by the post-call pipeline and the failed-extraction re-read
    (`workers/extraction_reread`, D-841), so a re-read is the same reading, metered the
    same way, and never a second copy of it. `reasoning_off` is the re-read of a truncated
    reading: Sarvam is asked with reasoning off from the first request. `reuse=False` reads
    the call even when a stored reading would be reused: the operator's re-read of readings
    that stored nothing (`scripts/reread_extractions`). `facts` is where the call got to
    (`_step_facts`): the reading is asked against it and settled by it before it is stored,
    a reused reading included."""
    schema_version = spec.version
    # `snapshot.transcript`, NOT `transcript_text`: the two agreed until
    # `extractor_transcript` started dropping wordless turns, and this one has to keep agreeing with
    # `EXTRACTION_OWED_SQL` — whose transcript half is `EXISTS (transcript_turns)`, and
    # a blank turn is still a row. A call that reads "not owed" here and "owed" there is
    # a call `report_stalled_pipeline` alarms on and the poller re-drives forever.
    needs_extraction = bool(spec.fields or snapshot.transcript)
    # THE SPAN THIS WHOLE EXERCISE IS FOR. A model round trip lives in here, and it is
    # the stage most likely to own the missing minutes — a 30s extraction timeout
    # (EXTRACTION_TIMEOUT_S) plus an ARQ retry is a lead that arrives late with nothing
    # in the logs to say why. `input_bytes` is the transcript's SIZE, never its text.
    with span(
        "pipeline.extract",
        call_id=str(call_id),
        field_count=len(spec.fields),
        input_bytes=len(transcript_text.encode("utf-8", "replace")),
    ) as stage:
        # A re-run reuses the extraction a previous run already paid for (see
        # `_settled_extraction` for the three conditions that refuse the reuse) — the
        # same guard-before-the-third-party shape as `_copy_recording_once`, on the
        # other stage that pays one.
        extraction = (
            await _settled_extraction(tenant_id, call_id, schema_version=schema_version)
            if needs_extraction and reuse
            else None
        )
        reused = extraction is not None
        # Which runner read this call, written to `call_extractions.model` so the row can
        # say whether a model or the offline baseline produced it (first-call review F-4).
        # None on a reuse: the stored name stands.
        extraction_model: str | None = None
        # A campaign's goal is judged in the same request (no second model call) and settles
        # the verdict against the steps below.
        goal = await _campaign_goal(tenant_id, call_id) if needs_extraction else None
        if needs_extraction and extraction is None:
            # Through the module, so a test that substitutes `extraction.get_extractor`
            # substitutes the pass that is metered too.
            extractor = extraction_module.get_extractor()
            if reasoning_off and isinstance(extractor, SarvamExtractor):
                extractor = extractor.without_reasoning()
            # Key moments ride in the SAME request (founder, 11 Oct 2026): no second model
            # call, only the extra output tokens, metered below with the rest.
            brief = await load_moments_brief(tenant_id, agent_id, call_id=call_id)
            extraction = await extract_call(
                spec,
                transcript_text,
                extractor=extractor,
                moments=brief,
                languages=await _agent_languages(tenant_id, agent_id),
                outcomes=business_outcomes,
                retry_without_unlisted=True,
                goal=goal,
                setting=CallSetting(
                    business_name=await _business_name(tenant_id),
                    called_at=snapshot.started_at,
                    agent_name=await _agent_name(tenant_id, agent_id),
                    direction=direction,
                    steps=step_truth.prompt_note(facts) if facts is not None else None,
                ),
            )
            extraction = reconcile_goal(extraction, goal=goal, outcomes=business_outcomes)
            kept, borrowed = without_borrowed(
                extraction.data,
                spec,
                turns=snapshot.transcript or [],
                business_texts=brief_texts(brief),
            )
            if borrowed:
                extraction = extraction.model_copy(update={"data": kept})
                log.info(
                    "extraction_borrowed_value_dropped",
                    extra={
                        "tenant_id": str(tenant_id),
                        "call_id": str(call_id),
                        "fields": sorted(borrowed),
                    },
                )
            extraction_model = extractor.model_name
            await _meter_extraction(
                tenant_id,
                call_id,
                extractor,
                moments_returned=len(extraction.moments),
            )
        set_span_attributes(
            stage,
            extract_status=(
                "skipped" if extraction is None else ("valid" if extraction.valid else "invalid")
            ),
            extract_reused=reused,
        )

    if extraction is not None and facts is not None:
        # Before the moments and the persist, so nothing stored or shown claims a step the
        # call did not reach (`workers/step_truth`).
        settled, changed = step_truth.settle(
            extraction, facts, spec, goal=goal, outcomes=business_outcomes
        )
        if changed:
            extraction = reconcile_goal(settled, goal=goal, outcomes=business_outcomes)
            log.info(
                "extraction_settled_by_steps", extra={"call_id": str(call_id), "fields": changed}
            )
    if extraction is not None:
        # Before the moments and the persist, so a rejected name is neither a "Name
        # captured" marker on the call nor a lead's name (`caller_name`).
        agent_names, business_names = await _agent_self_names(tenant_id, call_id)
        cleaned, dropped = without_self_names(
            extraction.data,
            agent_names=agent_names,
            business_names=business_names,
            turns=snapshot.transcript or [],
            caller_names=await _known_caller_names(tenant_id, call_id),
        )
        if dropped:
            extraction = extraction.model_copy(update={"data": cleaned})
            log.info(
                "extraction_self_name_dropped",
                extra={"tenant_id": str(tenant_id), "call_id": str(call_id)},
            )
        # STEP 3d' — the call back the caller asked for and the call did not book. Before the
        # moments, whose "claimed but not done" check counts a call back booked on this call:
        # booked after them, the first run marked a claim the same run made good, and only a
        # re-run took the marker away. Before the outcome too, so a booked one reads "Call
        # back booked" rather than "Needs you".
        await book_asked_callback(
            tenant_id,
            agent_id,
            call_id,
            snapshot,
            extraction,
            direction=direction or snapshot.direction,
            opted_out=opt_out_signal is not None,
        )
        # STEP 3b — the key moments a client jumps to instead of replaying the call
        # (D-156). The derived half is a string match over the turns just persisted; the
        # model half came back with the extraction above. On a reuse the model's earlier
        # suggestions are read back, because the reused extraction carries none and a
        # re-drive must not quietly drop them.
        field_labels = {field.key: field.label for field in spec.fields}
        suggested = (
            field_backed(
                await _stored_model_moments(tenant_id, call_id),
                captured=extraction.data.keys(),
                caller_turns={t.idx for t in snapshot.transcript if t.speaker == "caller"},
                # A reused reading was read from an earlier transcript, whose words a
                # re-fetched one need not share.
                values=extraction.data,
                turn_texts={t.idx: t.text for t in snapshot.transcript},
            )
            if reused
            else model_moments(
                extraction.moments,
                line_turns=prompt_line_turns(snapshot.transcript),
                field_labels=field_labels,
                redact=lambda label: redact(label).text,
                captured=extraction.data.keys(),
                unheard=likely_cut_off(snapshot.transcript),
                values=extraction.data,
                denies=OfflineExtractor.denies,
            )
        )
        moments = merge_moments(
            derive_moments(
                turns=snapshot.transcript,
                extraction=extraction.data,
                field_labels=field_labels,
                opt_out_turn_idx=opt_out_signal.turn_idx if opt_out_signal else None,
                unheard=likely_cut_off(snapshot.transcript),
                claimed_not_done_turn_idx=await _claim_without_action(
                    tenant_id,
                    call_id,
                    snapshot,
                    acted=opt_out_signal is not None,
                ),
            ),
            suggested,
        )
        # A call-back time the caller named, as the day and time it resolves to: the booked
        # call back's slot, else the day worked out from the call's date. After the booking
        # above and after the moments, which check a value against the caller's own words.
        async with tenant_session(tenant_id) as session:
            booked = await reading_truth.load_booked_facts(session, tenant_id, call_id)
        resolved = reading_truth.callback_times(
            extraction.data,
            spec,
            booked,
            asked=extraction.callback_requested,
            requested_day=extraction.requested_callback_date,
            requested_clock=extraction.requested_callback_time,
        )
        if resolved:
            extraction = extraction.model_copy(update={"data": extraction.data | resolved})
            log.info(
                "extraction_callback_time_resolved",
                extra={"call_id": str(call_id), "fields": sorted(resolved)},
            )
        with span(
            "pipeline.extraction_persist",
            call_id=str(call_id),
            field_count=len(extraction.data),
            moment_count=len(moments),
        ):
            await _persist_extraction(
                tenant_id,
                call_id,
                extraction,
                schema_version=schema_version,
                moments=moments,
                model=extraction_model,
            )
        if extraction.unlisted and not reused:
            # The second caller asking for something no choice fits brings it to the owner
            # as a suggestion (D-889). After the persist, so this call is counted.
            async with tenant_session(tenant_id) as session:
                await queue_on_repeat(
                    session, tenant_id=tenant_id, call_id=call_id, unlisted=extraction.unlisted
                )

    return extraction


async def book_asked_callback(
    tenant_id: UUID,
    agent_id: UUID,
    call_id: UUID,
    snapshot: ExecutionSnapshot,
    extraction: ExtractionOutput | None,
    *,
    direction: str,
    opted_out: bool,
) -> None:
    """STEP 3d', run by `_extract_stage` and so by the failed-reading re-read too
    (`workers/extraction_reread`): when the first reading failed at the provider, the
    caller's "call me later" is known only from the second. `book_requested_callback` books
    once per call, so a re-run books nothing more. Only on a model's reading (`next_step_by`
    is set only by one): the offline runner's keyword match over the whole call, agent lines
    included, is too weak to ring somebody on.
    """
    if not (
        extraction is not None
        and model_answered(extraction)
        and extraction.next_step_by is not None
        and extraction.callback_requested
        and snapshot.status == "completed"
    ):
        return
    with span("pipeline.after_call_callback", call_id=str(call_id)) as stage:
        async with tenant_session(tenant_id) as session:
            booked = await book_requested_callback(
                session,
                tenant_id=tenant_id,
                agent_id=agent_id,
                call_id=call_id,
                engine_call_id=snapshot.engine_call_id,
                phone_e164=_party_e164(
                    snapshot.from_e164 if direction == "inbound" else snapshot.to_e164
                ),
                call_at=snapshot.started_at or datetime.now(UTC),
                extraction=extraction,
                opted_out=opted_out,
            )
        set_span_attributes(
            stage, booked=booked is not None, time_from=booked.time_from if booked else "none"
        )


def reconcile_goal(
    extraction: ExtractionOutput, *, goal: str | None, outcomes: Sequence[BusinessOutcome]
) -> ExtractionOutput:
    """The campaign goal verdict and the business outcome made to agree.

    Campaign goals are usually picked from the agent's own outcome labels, so the same
    result can be read twice in one answer, and the two readings disagreed: an installed app
    read "Technical assistance provided" beside "goal reached", and its twin call "goal
    unclear" (4 Nov 2026). The goal verdict wins, because it is the one question the
    campaign was placed to answer and it carries its own reason: reached means the outcome
    that names the goal; not reached means no outcome that claims it.
    """
    if not goal or extraction.goal_reached is None:
        return extraction
    named = match_outcome(goal, outcomes)
    if named is None:
        return extraction
    if extraction.goal_reached == "yes" and extraction.business_outcome != named.key:
        return extraction.model_copy(update={"business_outcome": named.key})
    if extraction.goal_reached != "yes" and extraction.business_outcome == named.key:
        return extraction.model_copy(update={"business_outcome": None})
    return extraction


async def _business_name(tenant_id: UUID) -> str | None:
    """The business's name as it spells it (`organizations.name`)."""
    async with tenant_session(tenant_id) as session:
        name = (
            await session.execute(
                text("SELECT name FROM organizations WHERE id = :tid"), {"tid": tenant_id}
            )
        ).scalar()
    return str(name) if name else None


async def _agent_name(tenant_id: UUID, agent_id: UUID) -> str | None:
    """The agent's name as the business spelt it (`agents.name`)."""
    async with tenant_session(tenant_id) as session:
        name = (
            await session.execute(
                text("SELECT name FROM agents WHERE id = :aid"), {"aid": agent_id}
            )
        ).scalar()
    return str(name) if name else None


async def _agent_self_names(
    tenant_id: UUID, call_id: UUID
) -> tuple[frozenset[str], frozenset[str]]:
    """The agent's and the business's own names, folded (`caller_name.self_names`), read with
    every script the call may have spoken so a taught Telugu spelling is matched too."""
    agent, business, bodies = await _spoken_scripts(tenant_id, call_id)
    read = [
        self_names(agent_name=agent, business_name=business, script_body=body)
        for body in (None, *bodies)
    ]
    return (
        frozenset[str]().union(*(agents for agents, _ in read)),
        frozenset[str]().union(*(businesses for _, businesses in read)),
    )


async def _known_caller_names(tenant_id: UUID, call_id: UUID) -> tuple[str, ...]:
    """The names we already hold for the person on this call: the lead it was placed for, the
    agent's lead on the other party's number (what the caller lookup greets a repeat caller
    with) and the campaign row it dialled (`campaign_contacts.last_call_id` is that row's one
    link to the call). The agent is handed each as `lead_name`, so it says it first."""
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT l.name FROM calls c JOIN leads l ON l.id = c.lead_id "
                    "WHERE c.id = :cid AND l.name IS NOT NULL "
                    "UNION ALL SELECT l.name FROM calls c JOIN leads l "
                    "ON l.agent_id = c.agent_id AND l.deleted_at IS NULL AND l.phone_e164 = "
                    "CASE WHEN c.direction = 'outbound' THEN c.to_e164 ELSE c.from_e164 END "
                    "WHERE c.id = :cid AND l.name IS NOT NULL "
                    "UNION ALL SELECT cc.name FROM campaign_contacts cc "
                    "WHERE cc.last_call_id = :cid AND cc.name IS NOT NULL"
                ),
                {"cid": call_id},
            )
        ).all()
    return tuple(str(row[0]) for row in rows)


def call_event_data(
    call_id: UUID,
    *,
    lead_id: UUID | None,
    direction: str,
    duration_s: int | None,
    outcome: OutcomeTag | None,
    extraction: ExtractionOutput | None,
    summary: str | None,
    business_outcome: BusinessOutcome | None,
) -> dict[str, Any]:
    """The `data` of `call.completed` and `call.updated` (docs/WEBHOOKS.md §1.2), keyed as
    `integrations.CALL_EVENT_COLUMNS` lists them.

    The SUMMARY, never the transcript: a transcript does not leave on a webhook except
    through an endpoint's own opt-in. The summary is derived from the transcript, so it is
    redacted on the way out (SEC-COMP §4), as `notifications._compose` does. The captured
    details ride under `integrations.FIELDS_KEY`, keyed by the agent's own schema
    (`event_fields`).
    """
    _hint, sentiment = _call_reading(extraction)
    return {
        "call_id": str(call_id),
        "lead_id": str(lead_id) if lead_id else None,
        "direction": direction,
        "duration_s": duration_s,
        "outcome": outcome,
        "sentiment": sentiment,
        "summary": redact(summary).text if summary else None,
        "business_outcome": business_outcome.key if business_outcome else None,
        "business_outcome_label": business_outcome.label if business_outcome else None,
        integrations.FIELDS_KEY: event_fields(extraction.data if extraction else None),
    }


async def outcome_to_tell(
    session: AsyncSession, call_id: UUID, derived: OutcomeTag | None
) -> OutcomeTag | None:
    """The outcome on the call now. One derived earlier in this run may be out of date: a person
    can call off the call back it names before the run tells anybody. The lock is the one
    `callbacks/on_call` takes, so whichever comes second tells the change."""
    row = (
        await session.execute(
            text("SELECT outcome_tag FROM calls WHERE id = :cid FOR UPDATE"), {"cid": call_id}
        )
    ).first()
    return derived if row is None else cast("OutcomeTag | None", row[0])


def event_fields(data: dict[str, Any] | None) -> dict[str, Any]:
    """The details a call captured, as a call event carries them: keyed by the agent's own
    schema, empty answers left out, and every text answer redacted like the summary, since
    each was read out of the same transcript."""
    return {
        str(key): redact(value).text if isinstance(value, str) else value
        for key, value in (data or {}).items()
        if value is not None and value != "" and value != []
    }


def _json(value: Any) -> str:
    return json.dumps(value, default=str)


async def lock_call_writes(session: AsyncSession, call_id: UUID) -> None:
    """Serialize this CALL's non-idempotent post-call writes for the rest of the
    transaction. Take it BEFORE the read that decides whether to write.

    THE SHAPE IT GUARDS. Two places in this pipeline decide "have we already done this
    for this call?" and then act on the answer — `_meter` (the append-only usage ledger)
    and step 8's CRM fan-out (`_crm_already_notified`). The hot-lead alert needs no lock:
    `enqueue_outbox_once` lets the database decide. Each of the two is a read-then-write,
    which under two overlapping runs of the same call means both read "not yet" and both
    write. The damage is not symmetric with the idempotent stages around them:
    `usage_events` carries an append-only trigger, so a double meter is a double charge
    that only a hand-written compensating entry can answer, and a second outbox row is a
    second CRM delivery with a FRESH delivery id — which is the one thing the client's own
    receiver cannot deduplicate.

    Measured rather than assumed: two concurrent `_meter` calls for one call wrote ten
    usage rows for a five-row call and counted its minutes into `spend_state` twice
    (`tests/postcall_concurrency_test.py`, which removes this lock to show the test can
    still see it).

    ONE KEY FOR THE CALL, not one per stage. Two runs of one call must serialize as a
    unit — separate keys would let run A finish metering and run B start notifying while
    A is still deciding — and one key also means there is no ordering to get wrong
    between them. `charge_for_call`'s `credit:{tenant_id}` is always taken AFTER this
    one and by nothing that holds it first, so there is no cycle.

    `pg_advisory_xact_lock` is the house primitive for a read-then-write
    (`billing.lock_tenant_credits`, `compliance.audit`, `ops.secret_service`,
    `ops.config_service`), released by COMMIT or ROLLBACK, with no lease to tune
    (postgresql.org/docs/16/functions-admin.html#FUNCTIONS-ADVISORY-LOCKS).
    """
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"call:{call_id}"},
    )


async def _crm_already_notified(session: AsyncSession, call_id: UUID) -> bool:
    """Has the outbound CRM fan-out already been promised for this call?

    One indexed row read on the primary key, inside the tenant's session, where the
    containment scan of the whole outbox used to be (P6.7). Deliberately a fresh SELECT
    rather than a value threaded down from `_load_call_context`: it is read AFTER
    `lock_call_writes` in the same transaction, which is what makes it the current answer
    rather than one from before a concurrent run committed.
    """
    row = (
        await session.execute(
            text("SELECT crm_notified_at FROM calls WHERE id = :cid"), {"cid": call_id}
        )
    ).first()
    return row is not None and row[0] is not None


async def _our_forwarding_check(session: AsyncSession, call_id: UUID) -> bool:
    return bool(
        (
            await session.execute(
                text("SELECT forwarding_test_id IS NOT NULL FROM calls WHERE id = :cid"),
                {"cid": call_id},
            )
        ).scalar()
    )


async def _mark_crm_notified(session: AsyncSession, call_id: UUID) -> None:
    """Stamp the fan-out, in the transaction that enqueued it.

    `WHERE crm_notified_at IS NULL` so a re-run cannot move the timestamp forward: this
    column answers "when did the client first hear about this call", and a value that
    drifts on every replay is not that.
    """
    await session.execute(
        text(
            "UPDATE calls SET crm_notified_at = now(), updated_at = now() "
            "WHERE id = :cid AND crm_notified_at IS NULL"
        ),
        {"cid": call_id},
    )


async def _stored_turns(tenant_id: UUID, call_id: UUID) -> list[TranscriptTurn]:
    """The turns a run of this pipeline already stored for the call, RAW text, in order."""
    async with tenant_session(tenant_id) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT idx, speaker, text, text_redacted, lang, start_ms, end_ms, "
                    "start_approximate FROM transcript_turns "
                    "WHERE call_id = :cid AND tenant_id = :tid ORDER BY idx"
                ),
                {"cid": call_id, "tid": tenant_id},
            )
        ).all()
    return [
        TranscriptTurn(
            call_id=str(call_id),
            idx=int(row[0]),
            speaker=row[1],
            text=str(row[2] or ""),
            text_redacted=row[3],
            lang=row[4],
            start_ms=row[5],
            end_ms=row[6],
            start_approximate=bool(row[7]),
        )
        for row in rows
    ]


async def _persist_transcript(tenant_id: UUID, call_id: UUID, snapshot: ExecutionSnapshot) -> str:
    """Store raw + redacted turns. Idempotent on (call_id, idx) so a re-run rewrites
    rather than duplicates.

    **A RE-RUN REPLACES THE TRANSCRIPT; IT DOES NOT MERGE TWO READINGS OF IT** (D-187).
    The upsert used to refresh `text` and `text_redacted` and leave `speaker`, `lang`,
    `start_ms` and `end_ms` at whatever the FIRST run wrote, and to leave any turn past
    the end of the new transcript in place. Both halves produce a row nobody spoke: the
    second run's words under the first run's speaker, and a tail belonging to a reading
    that has been superseded.

    It is reachable through our own parser rather than only through a fickle vendor.
    Bolna sends one prefix-tagged blob and `bolna.parse_transcript` indexes turns by
    POSITION, dropping a leading line it cannot attribute — so two fetches that disagree
    about the opening line are off by one for the whole call, and every turn inherits the
    other reading's speaker. `speaker` is not cosmetic: the extractor is speaker-aware
    (that is why `SAMPLE_TURNS` has the CALLER ask to book), and a mis-attributed turn is
    how a call becomes a hot lead nobody asked for.

    The delete is bounded to THIS call's tail and runs in the same transaction as the
    upserts, so a re-drive that is interrupted cannot leave the transcript shorter than
    either reading. An EMPTY new transcript still returns early and deletes nothing: one
    read coming back with no turns is not evidence that the turns we hold are wrong, and
    `_expected_artifacts` already treats an absent transcript as "nothing implied".

    What was WRITTEN FROM the old words goes with them: a line's English belongs to its
    words, not to its place, and the call-language summary told a shorter call. Both are
    owed again, so the language pass writes them from what is held now.
    """
    if not snapshot.transcript:
        return ""
    async with tenant_session(tenant_id) as session:
        held = {
            int(row[0]): row[1]
            for row in (
                await session.execute(
                    text(
                        "SELECT idx, text_redacted FROM transcript_turns "
                        "WHERE call_id = :cid AND tenant_id = :tid"
                    ),
                    {"cid": call_id, "tid": tenant_id},
                )
            ).all()
        }
        now_held: dict[int, str] = {}
        # A turn whose speaker or words differ from the stored one is a turn of a different
        # reading, so it is replaced rather than updated in place: the fresh row has no
        # `text_en` (an English line for words nobody now says), and its new `created_at`
        # is what tells `_settled_extraction` that the stored reading read other words.
        replaced = rowcount_of(
            await session.execute(
                text(
                    "DELETE FROM transcript_turns t USING unnest(CAST(:idxs AS int[]), "
                    "CAST(:speakers AS text[]), CAST(:texts AS text[])) AS n(idx, speaker, words) "
                    "WHERE t.tenant_id = :tid AND t.call_id = :cid AND t.idx = n.idx "
                    "AND (t.speaker, t.text) IS DISTINCT FROM (n.speaker, n.words)"
                ),
                {
                    "tid": tenant_id,
                    "cid": call_id,
                    "idxs": [turn.idx for turn in snapshot.transcript],
                    "speakers": [turn.speaker for turn in snapshot.transcript],
                    "texts": [turn.text for turn in snapshot.transcript],
                },
            )
        )
        for turn in snapshot.transcript:
            redacted = redact(turn.text)
            now_held[turn.idx] = redacted.text
            await session.execute(
                text(
                    "INSERT INTO transcript_turns (id, tenant_id, call_id, idx, speaker, text, "
                    "text_redacted, lang, start_ms, end_ms, start_approximate, created_at, "
                    "updated_at) "
                    "VALUES "
                    "(:id, :tid, :cid, :idx, :speaker, :text, :redacted, :lang, :start, :end, "
                    ":approx, "
                    "now(), now()) ON CONFLICT (call_id, idx) DO UPDATE SET "
                    "speaker = EXCLUDED.speaker, text = EXCLUDED.text, "
                    "text_redacted = EXCLUDED.text_redacted, lang = EXCLUDED.lang, "
                    "start_ms = EXCLUDED.start_ms, end_ms = EXCLUDED.end_ms, "
                    "start_approximate = EXCLUDED.start_approximate, "
                    "updated_at = now()"
                ),
                {
                    "id": uuid7(),
                    "tid": tenant_id,
                    "cid": call_id,
                    "idx": turn.idx,
                    "speaker": turn.speaker,
                    "text": turn.text,
                    "redacted": redacted.text,
                    "lang": turn.lang,
                    "start": turn.start_ms,
                    "end": turn.end_ms,
                    "approx": turn.start_approximate,
                },
            )
        # Whatever an EARLIER reading left that this one does not claim. `transcript_turns`
        # is tenant-scoped and is not an append-only ledger
        # (`db.registry.APPEND_ONLY_TABLES`), so this is a correction rather than a
        # rewrite of evidence — and the alternative is a call whose last turns come from a
        # transcript we no longer believe.
        #
        # Matched against the indices actually written rather than `idx >= len(turns)`:
        # contiguity is a property of today's parsers, not of `TranscriptTurn` (`idx` is
        # only constrained `ge=0`), and a length comparison would silently delete real
        # turns from the first adapter that numbers them any other way.
        await session.execute(
            text(
                "DELETE FROM transcript_turns WHERE tenant_id = :tid AND call_id = :cid "
                "AND NOT (idx = ANY(:kept))"
            ),
            {
                "tid": tenant_id,
                "cid": call_id,
                "kept": [turn.idx for turn in snapshot.transcript],
            },
        )
        if replaced or (held and held != now_held):
            # Even a call already `ready`: `_record_reading` asks nothing of one, and its
            # replaced turns would never be translated.
            await session.execute(
                text(
                    "UPDATE calls SET translation_state = 'pending', summary_local = NULL, "
                    "summary_language = NULL, "
                    # How far the script got was judged on the words replaced, and
                    # `step_progress.judge_call_steps` never judges a call it holds twice.
                    "step_progress = CASE WHEN CAST(:other_words AS boolean) THEN NULL "
                    "ELSE step_progress END, updated_at = now() "
                    "WHERE id = :cid AND tenant_id = :tid"
                ),
                {
                    "cid": call_id,
                    "tid": tenant_id,
                    "other_words": bool(replaced) or held.keys() != now_held.keys(),
                },
            )
    return extractor_transcript(snapshot.transcript)


def extractor_transcript(turns: Sequence[TranscriptTurn]) -> str:
    """The extraction model's input: one `speaker: words` line per turn, RAW text.

    D-739: an agent turn the caller probably spoke over is labelled for the extractor, so
    an offer or a price in it is not read as heard. One label per line, no new lines, so
    `moments.prompt_line_turns` still numbers the lines the same way.

    A turn with no words is not a line: `agent: ` with nothing after it carries no
    evidence, and a reading in which every turn came back blank (an STT that heard only
    noise) would otherwise reach the model as a page of speaker labels and buy a chargeable
    round trip to read them. `extract_call` turns the resulting empty string into the
    schema's own verdict without a provider call.
    """
    unheard = likely_cut_off(turns)
    return "\n".join(
        f"{UNHEARD_LABEL if turn.idx in unheard else turn.speaker}: {turn.text}"
        for turn in turns
        if turn.text.strip()
    )


async def _maybe_record_opt_out(
    tenant_id: UUID,
    call_id: UUID,
    snapshot: ExecutionSnapshot,
    signal: OptOutSignal | None,
) -> str:
    """ "Don't call me again", said on this call, becomes a `dnc_list` row.

    Returns what happened, for the stage span: `none` (nobody asked), `recorded`, or
    `already` (a previous run of this pipeline, or the in-call tool, got there first) —
    the three answers an operator asking "why was this number not suppressed" needs to
    tell apart, and they are indistinguishable from the outside.

    THE PHONE IS THE OTHER PARTY, on the same rule `_upsert_lead` uses: the caller on
    inbound, the recipient on outbound. Suppressing the wrong end would put OUR OWN
    number on a tenant's do-not-call list and stop every outbound call they place.

    `signal` is DETECTED BY THE CALLER, not here, because the same detection answers a
    second question — which turn to put a "caller asked not to be called again" marker on
    (D-156). Two `detect_opt_out` calls over one transcript could not disagree today, but
    the suppression and the marker would then be free to drift apart on the day the
    detector grows a parameter, and a marker pointing at a turn no suppression was made
    for is worse than no marker.
    """
    if signal is None:
        return "none"
    subject = snapshot.from_e164 if snapshot.direction == "inbound" else snapshot.to_e164
    if subject and snapshot.direction == "inbound":
        # A forwarded call that showed the business's own number (D-746, marked by STEP 1e):
        # suppressing it would put the business on its own list and leave the caller, who
        # did ask, dialable. It is the unattributable case.
        async with tenant_session(tenant_id) as session:
            hidden = (
                await session.execute(
                    text("SELECT caller_id_hidden FROM calls WHERE id = :cid"), {"cid": call_id}
                )
            ).scalar()
        if hidden:
            subject = None
    # A number that cannot be keyed is the same case. Handed on, the writer refuses it, and
    # that refusal ended the whole pipeline: no lead, no minutes, no CRM event for the call.
    subject = normalize_phone(subject) if subject else None
    if subject is None:
        # A completed call whose other end we cannot key. Loud, because the caller DID
        # ask and this is the one failure on this path that leaves them dialable.
        alert(
            "WORKER_TERMINAL",
            "opt_out_unattributable",
            detail=f"direction={snapshot.direction}",
            call_id=str(call_id),
        )
        return "unattributable"
    async with tenant_session(tenant_id) as session:
        record = await record_call_optout(
            session,
            tenant_id=tenant_id,
            raw_phone=subject,
            call_id=call_id,
            detected_by=DETECTED_POST_CALL,
            signal=signal,
        )
    return "recorded" if record.evidence_written else "already"


async def _meter_extraction(
    tenant_id: UUID, call_id: UUID, extractor: object, *, moments_returned: int = 0
) -> None:
    """Record the first post-call extraction pass at OUR cost, when it can be priced.

    Sarvam 105B is priced per token (VENDOR-PUBLISHED, `rates.SARVAM_LLM_PRICE_SOURCE`,
    read 10 Oct 2026), superseding D-36's "free". The pass is part of serving the call, so
    it lands under `ASSIST_FEATURE_CALL_EXTRACTION`, which the client's AI allowance never
    counts. The price is the operator-attested one or nothing (hard rule 7): unattested, or
    with no usage block, nothing is written — never a `qty = 0` row (D-140).

    In its own transaction after the call: the model was paid whether or not the rest of
    the pipeline lands, and a ref minted here means a retried pass is recorded again, which
    is correct because it was paid again.
    """
    if not isinstance(extractor, SarvamExtractor) or extractor.last_usage is None:
        return
    usage = extractor.last_usage
    if not llm_price_is_billable(SARVAM_DEFAULT_LLM):
        log.info(
            "extraction_cost_unpriced",
            extra={"call_id": str(call_id), "model": SARVAM_DEFAULT_LLM},
        )
        return
    async with tenant_session(tenant_id) as session:
        await record_ai_assist_usage(
            session,
            tenant_id=tenant_id,
            ref=new_assist_ref(),
            tokens_in=usage.prompt_tokens,
            tokens_out=usage.output_tokens,
            cached_tokens_in=usage.cached_tokens_in,
            model=SARVAM_DEFAULT_LLM,
            feature=ASSIST_FEATURE_CALL_EXTRACTION,
            extra_meta={
                "call_id": str(call_id),
                "cached_prompt_tokens": str(usage.cached_prompt_tokens),
                # The measured token counts, so the spend board can show what the pass
                # (key moments included) actually cost per call, not an estimate.
                "prompt_tokens": str(usage.prompt_tokens),
                "output_tokens": str(usage.output_tokens),
                "moments_returned": str(moments_returned),
                # Which ask's answer was used: `off` after a truncation retry, whose tokens
                # are summed into the counts above with the truncated ask's.
                "reasoning_effort": str(extractor.last_reasoning_effort),
            },
        )


async def load_moments_brief(
    tenant_id: UUID, agent_id: UUID, *, call_id: UUID | None = None
) -> MomentsBrief:
    """What the key-moments half of the extraction prompt knows about the business.

    The business type is the account's CONFIRMED one (`vertical_template`) or nothing: an
    unconfirmed account is never assumed to be any type (D-722). The goal and steps come from
    the script the call spoke: its campaign's (or the campaign it tested), else its line's
    (D-1019), else the agent's own (`live_prompt_id`, else the latest saved). The moment
    kinds the business cannot have come from its capability profile
    (`withheld_moment_kinds`), so a free app's call is never read for a purchase.
    """
    async with tenant_session(tenant_id) as session:
        caps = await capabilities_for(session, tenant_id)
        row = (
            await session.execute(
                text(
                    "SELECT o.vertical_template, COALESCE("
                    "(SELECT g.script FROM campaigns g WHERE g.id = c.campaign_id "
                    "  OR (c.campaign_id IS NULL AND c.id = ANY (g.test_call_ids)) LIMIT 1), "
                    "(SELECT l.script FROM inbound_lines l WHERE l.id = c.inbound_line_id), "
                    "pv.structured_script) "
                    "FROM agents a JOIN organizations o ON o.id = a.tenant_id "
                    "LEFT JOIN calls c ON c.id = CAST(:cid AS uuid) AND c.tenant_id = a.tenant_id "
                    "LEFT JOIN prompt_versions pv "
                    "  ON pv.id = COALESCE(a.live_prompt_id, a.system_prompt_id) "
                    "WHERE a.id = :aid AND a.tenant_id = :tid"
                ),
                {"aid": agent_id, "tid": tenant_id, "cid": call_id},
            )
        ).first()
    if row is None:
        return MomentsBrief()
    vertical, outline = row[0], script_outline(row[1])
    withheld = withheld_moment_kinds(
        takes_bookings=caps.takes_bookings.applies,
        takes_orders=caps.takes_orders.applies,
        quotes_prices=caps.quotes_prices.applies,
        has_premises=caps.has_premises.applies,
        sells=caps.sells.applies,
    )
    return MomentsBrief(
        withheld_kinds=sorted(withheld),
        business_type=business_type_label(vertical) if vertical else "",
        business_line=outline.business_line,
        agent_goal=outline.goal,
        script_steps=list(outline.steps),
    )


async def _prior_contact(tenant_id: UUID, call_id: UUID, party_e164: str | None) -> bool | None:
    """Did the business have this person on file before this call? None when the call
    names nobody we can look up, which leaves `false_history` unjudged.

    A campaign dial is prior contact by the no-cold-calls pledge (D-692). Otherwise a lead
    for the number that this call did not create is: an enquiry form, a portal lead or an
    earlier real call. A lead from a free-trial test call is not, unless the agent keeps
    caller memory, which recalls test calls too. Read before this call's lead upsert."""
    if not party_e164:
        return None
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT c.caller_id_hidden, c.campaign_id IS NOT NULL OR EXISTS ("
                    "  SELECT 1 FROM leads l WHERE l.phone_e164 = :phone "
                    "  AND l.first_call_id IS DISTINCT FROM c.id "
                    "  AND (l.source <> 'test_call' OR a.caller_memory_enabled)) "
                    "FROM calls c JOIN agents a ON a.id = c.agent_id WHERE c.id = :cid"
                ),
                {"cid": call_id, "phone": party_e164},
            )
        ).first()
    # A hidden caller id shows the business's own number, which says nothing about them.
    if row is None or row[0]:
        return None
    return bool(row[1])


async def _agent_languages(tenant_id: UUID, agent_id: UUID) -> tuple[str, ...]:
    """The agent's languages, primary first, for the extraction prompt to name; empty for
    an agent this tenant cannot see, which leaves the prompt on its default."""
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT language_primary, languages_extra FROM agents "
                    "WHERE id = :aid AND tenant_id = :tid"
                ),
                {"aid": agent_id, "tid": tenant_id},
            )
        ).first()
    if row is None:
        return ()
    return (str(row[0]), *(str(code) for code in row[1] or ()))


COMPLETED_ACTION_STATUSES: Final = reading_truth.COMPLETED_ACTION_STATUSES


async def _claim_without_action(
    tenant_id: UUID, call_id: UUID, snapshot: ExecutionSnapshot, *, acted: bool
) -> int | None:
    """The first agent turn the caller heard that says something was done, when nothing
    on this call did anything: no completed action, no call back booked, no opt-out (D-749).

    Nothing filters what the model says during a call, so this is where an owner learns their agent
    told a caller "your order is recorded" with no action behind it. Nothing is looked up when no
    turn makes such a claim.
    """
    unheard = set(likely_cut_off(snapshot.transcript))
    claim = None
    # A claim right after the caller said they did it acknowledges their act (D-906).
    caller_said = ""
    for t in snapshot.transcript:
        if t.speaker == "caller":
            caller_said = t.text
        elif (
            t.speaker == "agent"
            and t.idx not in unheard
            and claims_done(t.text, caller_said=caller_said)
        ):
            claim = t
            break
    if claim is None or acted:
        return None
    async with tenant_session(tenant_id) as session:
        done = (
            await session.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM action_invocations WHERE call_ref = :ecid "
                    "AND (status = ANY(:done) OR status LIKE 'http_2%')) "
                    "OR EXISTS (SELECT 1 FROM scheduled_callbacks WHERE source_call_id = :cid "
                    "OR source_execution_id = :ecid)"
                ),
                {
                    "ecid": snapshot.engine_call_id,
                    "cid": call_id,
                    "done": list(COMPLETED_ACTION_STATUSES),
                },
            )
        ).scalar()
    return None if done else claim.idx


async def _stored_model_moments(tenant_id: UUID, call_id: UUID) -> list[dict[str, Any]]:
    """The model-suggested moments an earlier run of this pipeline stored, for a re-run
    that reuses its extraction instead of asking the model again."""
    async with tenant_session(tenant_id) as session:
        stored = (
            await session.execute(
                text(
                    "SELECT moments FROM call_extractions WHERE call_id = :cid AND tenant_id = :tid"
                ),
                {"cid": call_id, "tid": tenant_id},
            )
        ).scalar()
    if not isinstance(stored, list):
        return []
    return [m for m in stored if isinstance(m, dict) and m.get("source") == "model"]


async def _settled_extraction(
    tenant_id: UUID, call_id: UUID, *, schema_version: int
) -> ExtractionOutput | None:
    """The extraction a PREVIOUS run of this pipeline already paid for, or None.

    **`_copy_recording_once`'s guard, on the other stage that pays a third party.** A
    re-entry is normal here — a webhook that arrives after the poller resolved the call
    (D-31), an ARQ retry after a transient failure in a LATER stage, a `_pipeline_settled`
    re-drive for a different missing artefact (`_expected_artifacts` names the cost in as
    many words: "re-driving a whole pipeline (including a billed extraction)") — and every
    one of them re-ran `extract_call`: a paid model round trip (the Sarvam chat leg is
    priced per token, `billing/rates.SARVAM_LLM_INR_PER_MTOK`) whose answer the first run
    already persisted. Reusing the stored row makes a re-drive for a missing CRM fan-out
    cost a SELECT instead of a model call — and, the half that is not about money, makes
    the extraction STABLE across re-drives: a model is not deterministic, so a re-run
    could silently rewrite `data` and `calls.summary` under a lead the client had already
    read, which is drift nobody asked for.

    RECONSTRUCTED FAITHFULLY: every field `_persist_extraction` writes is read back here,
    because the re-run persists this object again and a field left at its default would
    overwrite what the first run stored (`refusal_reason` was, and the Improve tab lost the
    reason). The fields that are NOT stored are the moment candidates (the stored moments
    are read back instead) and `requested_callback_date`/`requested_callback_time`, read
    only by the after-call booking, which books once per call.

    FIVE CONDITIONS REFUSE THE REUSE, each because a re-run is then the repair:

    - **no row** — the first run never got that far, which is the re-drive's whole reason;
    - **a turn written after the row** — the stored answer read an earlier transcript,
      typically none at all: an answered call settled before its transcript reached us and
      re-driven once it did (D-848). Turns are upserted on `(call_id, idx)`, so a re-run
      over the same transcript creates none and keeps the reuse;
    - **a no-words answer over a conversation** — `hung_up_early` stored while the caller
      has spoken: written by a run that read the call without its transcript (21 Oct 2026),
      and newer than the turns, so the condition above cannot see it;
    - **a different `schema_version`** — the agent's schema changed between runs, and the
      stored answer is an answer to a different question;
    - **`errors` carries `_model`** — the provider never answered at all (`extract_call`'s
      ladder), so the stored row is a placeholder for the retry this run IS.

    A row that is merely `valid=False` on schema grounds IS reused: the model answered,
    the answer stood and was shown, and re-paying for a non-deterministic second opinion
    is exactly the spend this guard exists to stop.
    """
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT ce.data, ce.valid, ce.errors, ce.needs_review, "
                    "       c.summary, c.sentiment, ce.outcome_hint, ce.out_of_scope, "
                    "       c.callback_requested, c.headline, c.next_step, ce.business_outcome, "
                    "       c.goal_reached, "
                    "       ce.unlisted, c.next_step_by, c.goal_reason, c.refusal_reason "
                    "FROM call_extractions ce "
                    "JOIN calls c ON c.id = ce.call_id AND c.tenant_id = ce.tenant_id "
                    "WHERE ce.call_id = :cid AND ce.tenant_id = :tid "
                    "  AND ce.schema_version = :ver "
                    "  AND NOT EXISTS (SELECT 1 FROM transcript_turns t "
                    "    WHERE t.call_id = ce.call_id AND t.tenant_id = ce.tenant_id "
                    "      AND t.created_at > ce.updated_at)"
                    "  AND NOT (ce.outcome_hint = 'hung_up_early' AND EXISTS (SELECT 1 "
                    "    FROM transcript_turns t WHERE t.call_id = ce.call_id "
                    "      AND t.tenant_id = ce.tenant_id AND t.speaker = 'caller' "
                    "      AND btrim(t.text) <> ''))"
                ),
                {"cid": call_id, "tid": tenant_id, "ver": schema_version},
            )
        ).first()
    if row is None:
        return None
    (
        data,
        valid,
        errors,
        needs_review,
        summary,
        sentiment,
        hint,
        out_of_scope,
        callback_requested,
        headline,
        next_step,
        business_outcome,
        goal_reached,
        unlisted,
        next_step_by,
        goal_reason,
        refusal_reason,
    ) = row
    errors = errors if isinstance(errors, dict) else {}
    if MODEL_FAILURE in errors:
        return None
    # The same coercions `extract_call` applies to a fresh answer, so a reconstructed
    # object and a fresh one cannot be judged by two different rules.
    return ExtractionOutput(
        data=data if isinstance(data, dict) else {},
        summary=str(summary or ""),
        headline=str(headline or ""),
        next_step=str(next_step or ""),
        next_step_by=next_step_owner(next_step_by),
        sentiment=sentiment if sentiment in ("positive", "neutral", "negative") else "neutral",
        outcome_tag=hint_of(hint),
        business_outcome=str(business_outcome) if business_outcome else None,
        goal_reached=goal_verdict(goal_reached),
        goal_reason=str(goal_reason or ""),
        refusal_reason=refusal_reason_of(refusal_reason),
        out_of_scope=bool(out_of_scope),
        callback_requested=bool(callback_requested),
        valid=bool(valid),
        errors=errors,
        needs_review=needs_review if isinstance(needs_review, dict) else {},
        unlisted=unlisted if isinstance(unlisted, dict) else {},
    )


async def _persist_extraction(
    tenant_id: UUID,
    call_id: UUID,
    extraction: ExtractionOutput,
    *,
    schema_version: int,
    moments: list[dict[str, Any]] | None = None,
    model: str | None = None,
) -> None:
    """One call has ONE extraction, however many times the pipeline runs.

    A re-run is normal here — a webhook that arrives after the poller already resolved
    the call re-enters the pipeline (D-31) — so this is an upsert rather than the plain
    INSERT it used to be, which filed a second extraction per replay and left the CRM
    with two answers and no way to say which one it read.

    It is a single `ON CONFLICT (tenant_id, call_id) DO UPDATE`, which closes the RACE
    as well as the replay: migration `d3b71c9a5e08` made that pair unique, so two
    pipeline runs on one call — an ARQ retry overlapping the reconciliation poller — can
    no longer both read "no row" and both insert. The read-modify-write this replaces
    depended on the ARQ job id (keyed on the call) to serialize them, which is a Redis
    convention rather than a database fact.

    `moments` rides the same row and the same upsert (D-156). It is DERIVED from this
    extraction and the transcript, so a re-run recomputes it and the upsert replaces it —
    exactly the behaviour `data` needs, for the same reason. Passing None writes NULL,
    which is "nobody has looked at this call" and is distinct from `[]`, "we looked and it
    had none": every row written before the column existed is the former, and a caller
    that cannot compute markers must not claim it found none.
    """
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "INSERT INTO call_extractions (id, tenant_id, call_id, schema_version, data, "
                "model, valid, errors, needs_review, moments, outcome_hint, out_of_scope, "
                "business_outcome, unlisted, created_at, updated_at) VALUES "
                "(:id, :tid, :cid, :ver, CAST(:data AS jsonb), :model, :valid, "
                "CAST(:errors AS jsonb), CAST(:needs_review AS jsonb), "
                "CAST(:moments AS jsonb), :hint, :out_of_scope, :business, "
                "CAST(:unlisted AS jsonb), now(), now()) "
                "ON CONFLICT (tenant_id, call_id) DO UPDATE SET "
                "  schema_version = EXCLUDED.schema_version, "
                "  model = COALESCE(EXCLUDED.model, call_extractions.model), "
                "  outcome_hint = EXCLUDED.outcome_hint, "
                "  business_outcome = EXCLUDED.business_outcome, "
                "  out_of_scope = EXCLUDED.out_of_scope, "
                "  data = EXCLUDED.data, "
                "  valid = EXCLUDED.valid, "
                "  errors = EXCLUDED.errors, "
                "  needs_review = EXCLUDED.needs_review, "
                "  moments = EXCLUDED.moments, "
                "  unlisted = EXCLUDED.unlisted, "
                "  updated_at = now()"
            ),
            {
                "id": uuid7(),
                "tid": tenant_id,
                "cid": call_id,
                "ver": schema_version,
                "data": _json(extraction.data),
                "model": model,
                "hint": extraction.outcome_tag if model_answered(extraction) else None,
                "out_of_scope": extraction.out_of_scope if model_answered(extraction) else None,
                "business": extraction.business_outcome if model_answered(extraction) else None,
                "valid": extraction.valid,
                "errors": _json(extraction.errors) if extraction.errors else None,
                # NULL when there is nothing to flag, matching `errors` and `moments`: an
                # empty map and "not computed" are the same for the reader, and NULL is the
                # smaller row.
                "needs_review": (
                    _json(extraction.needs_review) if extraction.needs_review else None
                ),
                "moments": _json(moments) if moments is not None else None,
                "unlisted": _json(extraction.unlisted) if extraction.unlisted else None,
            },
        )
        # The summary and the outcome are NOT written here: the summary has a second
        # source (the engine's own, STEP 3d) and the outcome is derived from facts this
        # pass does not hold (STEP 3e).
        _hint, sentiment = _call_reading(extraction)
        answered = model_answered(extraction)
        await session.execute(
            text(
                "UPDATE calls SET sentiment = :sentiment, "
                "callback_requested = :callback_requested, goal_reached = :goal_reached, "
                "goal_reason = :goal_reason, next_step_by = :next_step_by, "
                "refusal_reason = :refusal_reason, "
                "updated_at = now() WHERE id = :id AND tenant_id = :tid"
            ),
            {
                "sentiment": sentiment,
                "callback_requested": extraction.callback_requested if answered else None,
                "goal_reached": extraction.goal_reached if answered else None,
                # Model prose from the raw transcript, so stored redacted like `next_step`.
                "goal_reason": (
                    redact(extraction.goal_reason).text
                    if answered and extraction.goal_reason and extraction.goal_reached
                    else None
                ),
                "next_step_by": extraction.next_step_by if answered else None,
                "refusal_reason": extraction.refusal_reason if answered else None,
                "id": call_id,
                "tid": tenant_id,
            },
        )


def _call_reading(extraction: ExtractionOutput | None) -> tuple[str | None, str | None]:
    """`(outcome hint, sentiment)` as far as a model actually read the call, else NULLs.

    A provider failure comes back carrying the type's DEFAULT sentiment (`neutral`), which
    is not a reading. Unknown is NULL, which the CHECKs admit; the re-drive that repairs
    the extraction fills both in.
    """
    if extraction is None or not model_answered(extraction):
        return None, None
    return extraction.outcome_tag, extraction.sentiment


@dataclass(frozen=True, slots=True)
class _Reading:
    """What STEP 3d settled. `summary` is the English summary as stored (raw prose)."""

    summary: str | None
    state: str
    translation_state: str
    headline: str | None
    #: What the language pass still owes this call (D-931), as the key its one queued job
    #: is deduplicated on; None when it owes nothing. `queue_language_pass` acts on it.
    language_pass_key: str | None = None
    #: The call's turns are already in English (`ready`): the pass writes only summaries.
    summaries_only: bool = False


def _settle_summaries(
    *,
    engine_summary: str,
    model_summary: str,
    stored_local: str,
    language: str,
    caller_said: str = "",
    facts: step_truth.StepFacts | None = None,
    booked: reading_truth.BookedFacts | None = None,
) -> tuple[str, str, str | None, str]:
    """`(english, local, source, romanised)` before any translation.

    PRECEDENCE (founder decision 12): the engine's own summary first. Its language cannot be
    chosen, so its SCRIPT decides which of the two it is: an Indic script makes it the
    call-language one, Latin letters the English one unless it reads as the call's language
    romanised (`call_language.reads_as_romanised`). That summary is neither: on 25 Oct 2026
    "Customer Badangpet lo 5-bedroom house kavali ani..." was shown as the English summary.
    It is returned as `romanised`, the source the language pass writes both from. The
    extraction model's English summary fills the English slot when the engine's is not
    English, under the same test.

    One exception to the precedence: an English engine summary that calls the caller "he" or
    "she" gives way to our own English summary when that one does not. No prompt of ours
    reaches the engine's summary, and a gender the caller never stated read as a guess about
    them on the owner's screen (6 Nov 2026 call review: "guided him ... his Android phone").
    With no summary of ours to take its place, the engine's still stands: its facts outweigh
    the pronoun.

    The same holds for an engine summary that says how the caller felt or that the call
    ended well ("The call ended with the customer satisfied." over a call cut off mid-
    sentence, 19 Nov 2026 call review): ours, which is told to state only what was said,
    takes its place; with none, the engine's stands with the feeling taken out and every
    fact beside it kept (`without_feelings`). Whatever English is kept gets the same check,
    ours included, unless the caller's own words (`caller_said`) name the feeling. When that
    check changes the English and the call-language summary beside it is the engine's own,
    which no check of ours can read, that one is not kept: the language pass writes it again
    from the cleaned English, so the claim cannot survive in the other language.

    The same again for a summary that says a step of the script happened which the call
    did not reach (`facts`, `workers/step_truth`; 25 Nov 2026: "recorded an expense" on a
    call that ended as the agent asked for one): ours, settled against the steps before it
    got here, takes the engine's place; whatever English is kept has the false clause taken
    out and ends with where the call got to, built from the steps
    (`step_truth.with_where_it_got_to`).

    And for a summary that says something was booked, or the caller handed to a person,
    which the platform does not hold (`booked`, `workers/reading_truth`): ours takes the
    engine's place when it makes no such claim, and whatever English is kept reads
    "agreed" where it said "booked", with a hand-over that never connected taken out.
    """
    english, local, source = "", stored_local, None
    romanised: tuple[str, str] | None = None

    def overstates(summary: str) -> bool:
        return (facts is not None and step_truth.overstates(summary, facts)) or (
            booked is not None and bool(reading_truth.unsupported(summary, booked))
        )

    neutral_model = (
        bool(model_summary)
        and not call_language.reads_as_romanised(model_summary)
        and not genders_a_person(model_summary)
        and not asserts_feeling(model_summary)
        and not overstates(model_summary)
    )
    engine_guesses = (
        genders_a_person(engine_summary)
        or asserts_feeling(engine_summary)
        or overstates(engine_summary)
    )
    if engine_summary and call_language.has_indic_script(engine_summary):
        local = engine_summary
    elif engine_summary and call_language.reads_as_romanised(engine_summary):
        romanised = (engine_summary, "engine")
    elif engine_summary and not (engine_guesses and neutral_model):
        english, source = engine_summary, "engine"
    if not english and model_summary:
        if not call_language.reads_as_romanised(model_summary):
            english, source = model_summary, "extraction"
        elif romanised is None:
            romanised = (model_summary, "extraction")
    cleaned = without_feelings(english, said=caller_said)
    if facts is not None:
        cleaned = step_truth.without_unreached(cleaned, facts)
    if booked is not None:
        cleaned = reading_truth.checked(cleaned, booked)
    # An engine summary in the call's language is one no check of ours reads, so on a call
    # that stopped short it is written again from the checked English, whose code-built
    # clause says where it stopped.
    stopped_short = facts is not None and facts.incomplete
    if (cleaned != english or (stopped_short and english)) and local and local == engine_summary:
        local = stored_local if stored_local != engine_summary else ""
    english = cleaned
    if facts is not None:
        # Two parts (W3.5): the prose, then where the call got to, from the step reading.
        english = step_truth.with_where_it_got_to(english, facts)
    if call_language.is_english(language):
        # An English call has nothing to translate into; the words are the only summary.
        if not english and romanised is not None:
            english, source = romanised
        return english, "", source, ""
    return english, local, source, romanised[0] if romanised is not None and not english else ""


def stored_insights(insights: CallInsights | None) -> str | None:
    """`calls.insights` as written: the engine's reading with every customer-quoted text
    (objections, issues, the next step's note) redacted like `next_step` (hard rules 5 and
    6), as JSON. None when the engine sent no reading."""
    if insights is None:
        return None
    redacted = insights.model_copy(
        update={
            "objections": [
                o.model_copy(update={"text": redact(o.text).text}) for o in insights.objections
            ],
            "issues": [i.model_copy(update={"text": redact(i.text).text}) for i in insights.issues],
            "next_step": insights.next_step.model_copy(
                update={"note": redact(insights.next_step.note).text}
            )
            if insights.next_step is not None
            else None,
        }
    )
    return redacted.model_dump_json()


async def _record_reading(
    tenant_id: UUID,
    call_id: UUID,
    snapshot: ExecutionSnapshot,
    extraction: ExtractionOutput | None,
    *,
    facts: step_truth.StepFacts | None = None,
) -> _Reading:
    """STEP 3d: the summaries as the call already has them, the headline and the next step.
    `facts` is where the call got to: no summary kept may say an unreached step happened.

    No model round trip (D-931): what the engine and the extraction wrote is stored as it
    is, and what is missing in the other language is owed to the language pass, which
    `queue_language_pass` queues after the lead. `next_step` and the headline come from the
    extraction, so the outcome (STEP 3e) never waits on a translation.

    `summary_state` is what lets the screen say "writing" (pending, before this runs),
    "none" (empty: nothing was said, or only the offline runner read it), "could not be
    written" (failed: the model failed and the engine wrote none) or show the summary.
    """
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    f"SELECT COALESCE(a.language_primary, {BUSINESS_LANGUAGE_SQL}), "
                    "c.summary_local, c.translation_state, c.summary, c.summary_source, "
                    "(SELECT o.name FROM organizations o WHERE o.id = c.tenant_id) "
                    "FROM calls c JOIN agents a ON a.id = c.agent_id "
                    "WHERE c.id = :cid AND c.tenant_id = :tid"
                ),
                {"cid": call_id, "tid": tenant_id},
            )
        ).first()
        turns = (
            await session.execute(
                text(
                    "SELECT idx, COALESCE(text_redacted, ''), text_en, speaker "
                    "FROM transcript_turns "
                    "WHERE call_id = :cid AND tenant_id = :tid ORDER BY idx"
                ),
                {"cid": call_id, "tid": tenant_id},
            )
        ).all()
        booked = await reading_truth.load_booked_facts(session, tenant_id, call_id)
    if row is None:
        raise RuntimeError(f"call {call_id} not found for the call reading")
    agent_language = str(row[0] or platform_default_language(tenant_id))
    language = call_language.call_language([t[1] for t in turns], agent_language=agent_language)
    answered = extraction is not None and model_answered(extraction)
    model_failed = extraction is not None and not answered
    english, local, source, romanised = _settle_summaries(
        engine_summary=(snapshot.engine_summary or "").strip(),
        model_summary=extraction.summary.strip() if extraction is not None and answered else "",
        stored_local=str(row[1] or ""),
        language=language,
        caller_said=call_language.caller_english(
            [(str(t[3]), str(t[1]), t[2]) for t in turns], language=language
        ),
        facts=facts,
        booked=booked,
    )

    stored_english = str(row[3] or "")
    if (
        not english
        and stored_english
        and row[4] is None
        and not call_language.reads_as_romanised(stored_english)
    ):
        # The language pass's English from an earlier run (it records no `summary_source`):
        # kept, or a re-drive would blank it and owe the same pass again.
        english = reading_truth.checked(stored_english, booked)
    if romanised and not local and not english:
        # The call's language in Latin letters stands as its call-language summary until the
        # language pass writes the two real ones from it (D-931): the screen shows the
        # caller's words now, never "nothing was said".
        local = romanised

    translation_state = str(row[2] or "pending")
    # A call already `ready` sends no turns again: a line the pass handed back unchanged
    # keeps `text_en` NULL and would otherwise be paid for on every re-drive and re-read.
    pending_turns = (
        []
        if translation_state == "ready"
        else call_language.untranslated_turns(
            [(int(idx), body, english_text) for idx, body, english_text, _speaker in turns],
            language=language,
        )
    )
    summaries_due = (
        not call_language.is_english(language)
        and bool(english or local)
        and (not english or not local or call_language.romanised_local(local, language=language))
    )
    pass_key: str | None = None
    if pending_turns or summaries_due:
        # What the pass owes, as a key: a re-drive owing the same work queues nothing new,
        # and one owing more (turns that arrived later) queues its own job. The words are in
        # the key too: a re-drive whose reading replaced the turns owes the same indices
        # again, and an index-only key would dedupe that onto the job already spent.
        owed = "\x1f".join(f"{idx}\x1e{body}" for idx, body in pending_turns)
        pass_key = sha256(
            f"{owed}|{bool(english)}|{bool(local)}|{local[:64]}".encode()
        ).hexdigest()[:16]
    elif translation_state != "ready":
        translation_state = "not_needed"

    # `ready` when either summary exists: a call summarised only in its own language still
    # has a summary to read behind the toggle.
    if english or local:
        state = "ready"
    elif snapshot.status != "voicemail" and (
        turns or (model_failed and not snapshot.engine_summary) or talked(snapshot)
    ):
        # `empty` is read as "nothing was said". Turns with no summary from any source are
        # a summary we could not write, and an answered call with talk time and no turns
        # was not a silence: its transcript never reached us (D-848). A mailbox is not read,
        # so it owes none.
        state = "failed"
    else:
        state = "empty"
    model_headline = extraction.headline if extraction is not None and answered else ""
    if call_language.reads_as_romanised(model_headline):
        model_headline = ""
    # The headline and the next step are held to what the call booked like the summary
    # (`reading_truth`); a headline left with nothing is drawn from the checked summary.
    model_headline = reading_truth.checked_headline(model_headline, booked) or ""
    headline = (
        clip_headline(redact(model_headline).text)
        if model_headline
        else call_language.headline_from_summary(english)
    )
    next_step_text = extraction.next_step if extraction is not None and answered else ""
    next_step = reading_truth.checked_next_step(
        owner_step(redact(next_step_text).text)[:300] if next_step_text else None, booked
    )
    # The engine's summary is outside any prompt of ours and the name is transliterated by
    # ear, so the business's own spelling is restored on every English line we store.
    business_name = str(row[5]) if row[5] else None
    english = spell_business_name(english, business_name)
    headline = spell_business_name(headline, business_name) if headline else headline
    next_step = spell_business_name(next_step, business_name) if next_step else None

    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE calls SET summary = :summary, summary_source = :source, "
                "summary_local = :local, summary_language = :language, "
                "summary_state = :state, headline = :headline, next_step = :next_step, "
                "translation_state = :translation_state, "
                # A reading with no insights keeps the stored one: an extraction re-read
                # carries none, and the engine sends none once the call's content is deleted.
                "insights = COALESCE(CAST(:insights AS jsonb), insights), updated_at = now() "
                "WHERE id = :cid AND tenant_id = :tid"
            ),
            {
                "summary": english or None,
                "source": source if english else None,
                "local": local or None,
                "language": language if local else None,
                "state": state,
                "headline": headline or None,
                "next_step": next_step,
                "insights": stored_insights(snapshot.insights),
                "translation_state": translation_state,
                "cid": call_id,
                "tid": tenant_id,
            },
        )
    return _Reading(
        summary=english or None,
        state=state,
        translation_state=translation_state,
        headline=headline or None,
        language_pass_key=pass_key,
        summaries_only=translation_state == "ready",
    )


async def queue_language_pass(
    session: AsyncSession, *, tenant_id: UUID, call_id: UUID, reading: _Reading
) -> bool:
    """Queue the call's language pass (D-931): English for its turns and whichever summary
    it lacks. True when this run queued it.

    After the lead, the meter and the alerts, in the caller's transaction, so nothing a
    client is waiting on sits behind a model round trip of up to two minutes
    (`call_language.LANGUAGE_PASS_BUDGET_S`). Once per owed piece of work
    (`_Reading.language_pass_key`); `translation_state` turns `pending` only when a job was
    actually queued, so the screen's "Translating…" always has a job behind it.
    """
    if reading.language_pass_key is None:
        return False
    queued = await enqueue_outbox_once(
        session,
        job=LANGUAGE_PASS_JOB,
        payload={
            "tenant_id": str(tenant_id),
            "call_id": str(call_id),
            "payer": "pipeline",
            "summaries_only": reading.summaries_only,
        },
        dedupe_key=f"call-language:{call_id}:{reading.language_pass_key}",
    )
    if queued is None:
        return False
    await session.execute(
        text(
            "UPDATE calls SET translation_state = 'pending', updated_at = now() "
            "WHERE id = :cid AND tenant_id = :tid"
        ),
        {"cid": call_id, "tid": tenant_id},
    )
    return True


#: The facts STEP 3e reads, per call, in one statement. A call back counts when it was
#: booked on this call (by the call row, or by the conversation's own id when it was booked
#: before the row existed) and was not cancelled; the hand-over is the latest one.
_OUTCOME_FACTS_SQL = (
    "SELECT "
    "  EXISTS (SELECT 1 FROM scheduled_callbacks s "
    "          WHERE (s.source_call_id = c.id OR s.source_execution_id = c.engine_call_id) "
    "            AND s.status <> 'cancelled'), "
    "  (SELECT h.outcome FROM handoff_attempts h WHERE h.source_call_id = c.id "
    "     ORDER BY h.started_at DESC LIMIT 1), "
    "  ce.outcome_hint, ce.out_of_scope, c.callback_requested, c.status, "
    "  COALESCE(btrim(c.next_step), '') <> '', c.next_step_by, "
    f"  {CALLED_OFF_SQL} "
    "FROM calls c "
    "LEFT JOIN call_extractions ce ON ce.call_id = c.id AND ce.tenant_id = c.tenant_id "
    "WHERE c.id = :cid AND c.tenant_id = :tid"
)


async def _record_outcome(
    tenant_id: UUID, call_id: UUID, snapshot: ExecutionSnapshot
) -> OutcomeTag | None:
    """STEP 3e: derive `calls.outcome_tag` from facts (`crm/outcomes.derive_outcome`) and
    write it. Never `resolved`, never a default: unknown stays NULL."""
    caller_turns = sum(
        1 for turn in snapshot.transcript or [] if turn.speaker == "caller" and turn.text.strip()
    )
    async with tenant_session(tenant_id) as session:
        # A call back can be moved or called off while the call is being read: the lock
        # `callbacks/on_call` also takes makes the later of the two see the earlier.
        await session.execute(
            text("SELECT 1 FROM calls WHERE id = :cid FOR UPDATE"), {"cid": call_id}
        )
        row = (
            await session.execute(text(_OUTCOME_FACTS_SQL), {"cid": call_id, "tid": tenant_id})
        ).first()
        if row is None:
            return None
        (
            booked,
            handoff_outcome,
            hint,
            out_of_scope,
            callback_requested,
            row_status,
            next_step_due,
            next_step_by,
            called_off,
        ) = row
        # Called off after the call: the request is settled, so it is not what the call
        # still needs, and neither is a reading that only said "call them back".
        called_off = bool(called_off) and not booked
        owner = next_step_owner(next_step_by)
        outcome = derive_outcome(
            CallFacts(
                # The row's `completed` wins: the upsert writes it only from a reading
                # that stated it, while a snapshot can be a hint whose unstated status
                # reads `failed`, which made an answered call `missed` (D-848).
                status="completed" if row_status == "completed" else snapshot.status,
                duration_s=snapshot.duration_s,
                caller_turns=caller_turns,
                callback_booked=bool(booked),
                handoff_outcome=str(handoff_outcome) if handoff_outcome else None,
                hint=hint_of(hint),
                callback_requested=bool(callback_requested) and not called_off,
                out_of_scope=bool(out_of_scope),
                # Written by STEP 3d (`_record_reading`), which runs first on every path.
                next_step_due=bool(next_step_due),
                next_step_by="nobody" if called_off and not next_step_due else owner,
            )
        )
        await session.execute(
            text(
                "UPDATE calls SET outcome_tag = :outcome, updated_at = now() "
                "WHERE id = :cid AND tenant_id = :tid"
            ),
            {"outcome": outcome, "cid": call_id, "tid": tenant_id},
        )
        await restate_calls(session, [call_id])
    return outcome


async def _campaign_goal(tenant_id: UUID, call_id: UUID) -> str | None:
    """The goal of the campaign this call belongs to (its own dial, a call-back of one,
    D-914, or its Test call, which the campaign keeps in `test_call_ids` as the notes do),
    or None for a call outside a campaign or a campaign with no goal."""
    async with tenant_session(tenant_id) as session:
        goal = (
            await session.execute(
                text(
                    "SELECT g.goal FROM calls c JOIN campaigns g ON g.id = c.campaign_id "
                    "OR (c.campaign_id IS NULL AND c.id = ANY (g.test_call_ids)) "
                    "WHERE c.id = :cid AND c.tenant_id = :tid LIMIT 1"
                ),
                {"cid": call_id, "tid": tenant_id},
            )
        ).scalar()
    return str(goal) if goal else None


async def _agent_business_outcomes(tenant_id: UUID, agent_id: UUID) -> list[BusinessOutcome]:
    """The outcomes this agent's calls are read against (D-836), and its one AI draft queued
    when it has neither outcomes of its own nor a draft yet: the path an agent published
    before D-836 takes to get one."""
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT business_outcomes, business_outcomes_draft FROM agents "
                    "WHERE id = :aid AND tenant_id = :tid"
                ),
                {"aid": agent_id, "tid": tenant_id},
            )
        ).first()
        if row is None:
            return []
        if row[0] is None and row[1] is None:
            await agent_outcomes.queue_draft(session, tenant_id=tenant_id, agent_id=agent_id)
    outcomes, _starting = agent_outcomes.outcomes_in_use(row[0])
    return outcomes


async def _record_business_outcome(
    tenant_id: UUID, call_id: UUID, outcomes: list[BusinessOutcome], *, learned: bool = True
) -> BusinessOutcome | None:
    """STEP 3e, second half: write `calls.business_outcome` and its label from the stored
    model choice. A key the agent no longer offers (the owner removed it before a re-drive)
    leaves what the call already says alone, so a past call keeps its label.

    Not `learned` (the facts say the caller hung up early): no outcome and no goal reached,
    whatever the reading chose. A model reading a 28-second call where the caller only asked
    who was calling answered "goal reached", which moved the lead to Goal reached; the
    facts are the platform's, the reading is a guess about them."""
    if not learned:
        async with tenant_session(tenant_id) as session:
            await session.execute(
                text(
                    "UPDATE calls SET business_outcome = NULL, business_outcome_label = NULL, "
                    "goal_reached = CASE WHEN goal_reached = 'yes' THEN 'unclear' "
                    "ELSE goal_reached END, goal_reason = CASE WHEN goal_reached = 'yes' "
                    "THEN NULL ELSE goal_reason END, updated_at = now() "
                    "WHERE id = :cid AND tenant_id = :tid"
                ),
                {"cid": call_id, "tid": tenant_id},
            )
        return None
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT ce.business_outcome FROM call_extractions ce "
                    "WHERE ce.call_id = :cid AND ce.tenant_id = :tid"
                ),
                {"cid": call_id, "tid": tenant_id},
            )
        ).first()
        key = row[0] if row is not None else None
        chosen = next((o for o in outcomes if o.key == key), None)
        if key is not None and chosen is None:
            return None
        await session.execute(
            text(
                "UPDATE calls SET business_outcome = :key, business_outcome_label = :label, "
                "updated_at = now() WHERE id = :cid AND tenant_id = :tid"
            ),
            {
                "key": chosen.key if chosen else None,
                "label": chosen.label if chosen else None,
                "cid": call_id,
                "tid": tenant_id,
            },
        )
    return chosen


#: The after-call status ladder (founder decision 8). A lead moves UP it, only from a status
#: the system set, and `won`/`lost` are a person's verdicts it never reaches. The one step
#: down is `_withdraw_goal_stage`: a later call whose goal was judged not met.
_LEAD_STATUS_RANK: Final[dict[str, int]] = {"new": 0, "contacted": 1, "interested": 2, "hot": 3}
#: Campaign goal verdicts that do not show the goal met (`whyb_shared.extraction.
#: GoalVerdict`); None is a call no campaign goal was judged on.
_GOAL_NOT_SHOWN: Final = frozenset({"no", "unclear"})


def after_call_status(
    *,
    outcome: OutcomeTag | None,
    connected: bool,
    callback_requested: bool,
    sentiment: str | None,
    purpose: AgentPurpose,
    business_move: LeadMove | None = None,
    goal_reached: str | None = None,
) -> str | None:
    """Where one call moves its lead: `interested` on a booked or requested call back or, for
    a sales agent, a caller who sounded keen; `contacted` on any call that reached somebody;
    else nowhere.

    A support agent's caller sounding pleased is a helped caller, not an interested buyer
    (founder, 21 Nov 2026), so tone alone moves nobody there. `business_move` is how far the
    agent's own outcome for this call moves it (D-836), for either purpose: the higher of it
    and the rules above wins, and only on a call that connected.

    `goal_reached` is the call's campaign goal verdict (`calls.goal_reached`). Owners read
    `hot` as "Goal reached", so a call whose goal was judged not reached or unclear never
    raises its lead there, whatever outcome it chose: an "App installed" outcome marked Hot
    sat beside a goal of installing, adding a farm and recording an expense on a call that
    stopped before the expense (29 Nov 2026). It still counts as `interested`.
    """
    if business_move == "hot" and goal_reached in _GOAL_NOT_SHOWN:
        business_move = "interested"
    if outcome == "call_back_booked" or callback_requested:
        target: str | None = "interested"
    elif (
        purpose == "sales"
        and sentiment == "positive"
        and outcome in ("answered", "needs_you", "transferred")
    ):
        target = "interested"
    else:
        target = "contacted" if connected else None
    if (
        connected
        and business_move is not None
        and _LEAD_STATUS_RANK[business_move] > _LEAD_STATUS_RANK[target or "new"]
    ):
        target = business_move
    return target


async def _advance_lead_status(
    session: AsyncSession, lead_id: UUID, target: str, *, call_id: UUID, announce: bool = True
) -> bool:
    """Move the lead up to `target` when the rules allow. True when it moved.

    CAS in the WHERE clause (BACKEND-PATTERNS §5): only a status BELOW `target` on the
    ladder, and only one the system set. A person's choice (`status_set_by = 'person'`) is
    never overwritten, and a lead is never moved backwards.

    A move is a `lead.updated` for the client's CRM (docs/WEBHOOKS.md §1.1), in the same
    transaction. `announce=False` is for a lead created in this very transaction, whose
    `lead.created` is sent after the move and already carries the new status.
    """
    below = [
        status for status, rank in _LEAD_STATUS_RANK.items() if rank < _LEAD_STATUS_RANK[target]
    ]
    moved = rowcount_of(
        await session.execute(
            text(
                "UPDATE leads SET status = :target, status_set_by = 'system', "
                "status_set_at = now(), updated_at = now() "
                "WHERE id = :lid AND deleted_at IS NULL AND status_set_by = 'system' "
                "AND status = ANY(:below) "
                # An older call (a re-read, a re-drive) never raises the lead to Goal
                # reached over its latest call's judged "no": that is the newer verdict
                # `_withdraw_goal_stage` took the stage back on, and climbing over it would
                # undo the withdrawal the moment the earlier call was read again.
                "AND (CAST(:target AS text) <> 'hot' OR last_call_id IS NULL "
                "OR last_call_id = :cid OR NOT EXISTS (SELECT 1 FROM calls lc "
                "WHERE lc.id = leads.last_call_id AND lc.goal_reached = 'no' "
                "AND lc.outcome_tag IS DISTINCT FROM 'hung_up_early'))"
            ),
            {"lid": lead_id, "target": target, "below": below, "cid": call_id},
        )
    )
    if moved:
        await session.execute(
            text(
                "INSERT INTO lead_events (id, tenant_id, lead_id, type, payload, actor, "
                "created_at, updated_at) SELECT :id, l.tenant_id, l.id, 'status_change', "
                "jsonb_build_object('status', CAST(:target AS text), 'by', 'after_call_rules', "
                "'call_id', CAST(:cid AS text)), "
                "'system', now(), now() FROM leads l WHERE l.id = :lid"
            ),
            {"id": uuid7(), "lid": lead_id, "target": target, "cid": str(call_id)},
        )
        if announce:
            await emit_lead_updated(session, [lead_id])
    return bool(moved)


async def _withdraw_goal_stage(
    session: AsyncSession, lead_id: UUID, target: str, *, call_id: UUID
) -> bool:
    """Move a lead the system put at `hot` ("Goal reached") down to `target`, because its
    latest call judged the campaign goal NOT met. True when it moved.

    The ladder only climbs, so one early call read as reaching the goal kept the stage for
    every call after it: a caller who stopped before recording an expense, with a call back
    booked to finish, still read "Goal reached" (29 Nov 2026). The verdict is the state at
    the END of the call (`whyb_shared.extraction._goal_section`), so the latest call's
    "no" is newer evidence about the same question than an earlier call's "yes".

    Only `no` withdraws it. `unclear` means the call never came to the goal (a caller who
    said "call me later"), which says nothing against an earlier call that reached it. Only
    the lead's latest call (`last_call_id`, set by the upsert in this transaction), so a
    re-drive of an older call cannot undo a newer one. A person's stage is never touched.
    """
    moved = rowcount_of(
        await session.execute(
            text(
                "UPDATE leads SET status = :target, status_set_by = 'system', "
                "status_set_at = now(), updated_at = now() "
                "WHERE id = :lid AND deleted_at IS NULL AND status_set_by = 'system' "
                "AND status = 'hot' AND last_call_id = :cid"
            ),
            {"lid": lead_id, "target": target, "cid": call_id},
        )
    )
    if moved:
        await session.execute(
            text(
                "INSERT INTO lead_events (id, tenant_id, lead_id, type, payload, actor, "
                "created_at, updated_at) SELECT :id, l.tenant_id, l.id, 'status_change', "
                "jsonb_build_object('status', CAST(:target AS text), 'by', 'after_call_rules', "
                "'reason', 'goal_not_reached', 'call_id', CAST(:cid AS text)), "
                "'system', now(), now() FROM leads l WHERE l.id = :lid"
            ),
            {"id": uuid7(), "lid": lead_id, "target": target, "cid": str(call_id)},
        )
        await emit_lead_updated(session, [lead_id])
    return bool(moved)


async def _load_call_context(
    tenant_id: UUID, call_id: UUID
) -> tuple[ExtractionSchemaSpec, int, UUID, str, str, str]:
    """The call's agent, its direction, its disclosure line, and the schema ACTIVE AT
    EXTRACTION TIME.

    Direction comes from the stored call row rather than being re-derived: it decides
    which number belongs to the lead, and getting it wrong would file an outbound call
    under our own caller id.

    Leads render by the schema version stored on the row, so a later schema edit never
    rewrites an old lead (TRD §7).

    THE DISCLOSURE LINE RIDES ON THIS QUERY rather than getting its own. It comes from
    the same `agents` row this already joins, one column further along, and a second
    round trip for one string would put a per-call query on the pipeline's critical path
    to answer a question this statement was already standing next to. It is the agent's
    CURRENT line, not a snapshot of the one live when the call ran — the same
    approximation `_upsert_lead` accepts about the agent — and a tenant editing it
    mid-month can therefore make an old call read as undisclosed. That is visible and
    conservative (it can only turn True into False); the alternative is a
    `calls.disclosure_line_at_call` column, which is a real answer and a migration this
    finding does not call for. **D-163 widens that approximation by exactly one case**:
    a tenant who switches the account's AI notice off turns the verdict on their older
    calls from True to `None` (unknown), never to False — still the conservative
    direction, and the same column would fix both.
    """
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    # THE AI SENTENCE, AND ONLY WHEN THE AGENT WAS ASKED TO VOLUNTEER IT
                    # (D-163). `disclosure_played` answers "did the agent say the AI
                    # disclosure", so the needle is the AI half rather than the legacy
                    # bundle — an agent whose owner has switched the RECORDING notice off
                    # would otherwise be scored against a sentence it was never asked to
                    # say and report a breach on every call. When the AI toggle itself is
                    # off the needle is the empty string, which `disclosure_spoken` turns
                    # into `None`: nothing was required, so nothing is certified.
                    # WHAT IT NOTES IS THE CALL'S JOB'S (D-1028, `campaigns/notes`). A call with
                    # no job notes only the core. The version stays the agent's: it keys the
                    # labels of leads noted before D-1028.
                    "SELECT c.agent_id, c.direction, es.version, "
                    f"  {CALL_JOB_FIELDS_SQL}, "
                    f"  CASE WHEN {AI_NOTICE_SQL} THEN a.ai_disclosure_line ELSE '' END, "
                    # THE RECORDING SENTENCE, on the same toggle logic and for the same
                    # reason — an agent whose owner switched THIS notice off must not be
                    # scored against it. It rides on this statement rather than getting
                    # its own for the reason the AI line does: it is one column further
                    # along a row this query already holds, and a second per-call round
                    # trip to read one string would be on the pipeline's critical path.
                    f"  CASE WHEN {RECORDING_NOTICE_SQL} THEN a.recording_notice_line "
                    "  ELSE '' END "
                    "FROM calls c "
                    "JOIN agents a ON a.id = c.agent_id "
                    "LEFT JOIN extraction_schemas es ON es.id = a.extraction_schema_id "
                    f"{CALL_JOB_JOINS}"
                    "WHERE c.id = :cid AND c.tenant_id = :tid"
                ),
                {"cid": call_id, "tid": tenant_id},
            )
        ).first()
    if row is None:
        raise RuntimeError(f"call {call_id} not found for schema load")
    agent_id, direction, version, fields = row[0], str(row[1]), row[2], row[3]
    disclosure_line = str(row[4] or "")
    recording_notice_line = str(row[5] or "")
    # The core every business captures, then the job's own fields
    # (`whyb_shared.lead_fields`). A call with no job still captures the core.
    spec = ExtractionSchemaSpec(version=version or 1, fields=with_core(fields))
    return spec, spec.version, agent_id, direction, disclosure_line, recording_notice_line


async def _record_recording_notice(
    tenant_id: UUID,
    call_id: UUID,
    snapshot: ExecutionSnapshot,
    *,
    direction: str,
    notice_line: str,
    woven: Sequence[str] = (),
) -> bool:
    """File the `purpose='recording'` consent artefact for this call, if it is earned.

    `woven` are the words the notice writer wove into the call's opening to say it (D-971),
    which the engine speaks in place of `notice_line`; either is the notice.

    Returns whether a row was written. THREE CONDITIONS, all of them observed rather
    than assumed, and each one is a thing the row would otherwise be claiming falsely:

    1. **The agent was asked to announce it.** The account's recording notice off makes
       `notice_line` the empty string upstream, and there is no notice to be evidence of.
    2. **The announcement was observed in the transcript.** `disclosure_spoken` returns
       the same tri-state it does for the AI sentence, and only `True` counts — `None`
       (no transcript to judge) and `False` (looked, not found) are both "we did not
       observe it", and a compliance artefact may not be written on either.
    3. **The caller went on speaking afterwards.** This is the whole of what the row adds
       beyond "we said it": at least one caller turn AFTER the turn carrying the notice.
       A call where the notice played into a dead line, or where the caller hung up on
       hearing it, produces no artefact — which is the honest outcome, not a gap.

    **WHAT IT DOES NOT CLAIM.** Not that the caller AGREED — they said nothing about
    recording, and `compliance.consent.RECORDING_NOTICE_SOURCE` exists so the basis is
    written on the row instead of being inferred from it. Not that consent was required:
    that is OPERATIONS §2 gate 37(a), with an advocate. And not that the caller did not
    OBJECT — nothing in this repository detects an objection to recording (`detect_opt_out`
    reads a request not to be CALLED again, which is a different statement), so no
    sentence here says so.

    Hard rule 6: the evidence is the turn index and a hash prefix of the configured line.
    Never the line, never a turn, never the number.
    """
    if not notice_line or not snapshot.transcript:
        return False
    turns = snapshot.transcript
    said = next(
        (
            words
            for words in (notice_line, *woven)
            if words.strip() and disclosure_spoken(turns, disclosure_line=words) is True
        ),
        None,
    )
    if said is None:
        return False
    needle = normalize_utterance(said)
    spoken_at = next(
        (
            turn.idx
            for turn in turns
            if turn.speaker != "caller" and needle in normalize_utterance(turn.text)
        ),
        None,
    )
    if spoken_at is None or not any(
        turn.speaker == "caller" and turn.idx > spoken_at for turn in turns
    ):
        return False
    # The caller, not our own number: the subject of the record is the person on the
    # other end, resolved the same way `_upsert_lead` resolves it.
    caller = snapshot.from_e164 if direction == "inbound" else snapshot.to_e164
    if not caller:
        return False
    async with tenant_session(tenant_id) as session:
        if direction == "inbound":
            # A forwarded call that showed the business's own number, or our own forwarding
            # test arriving (STEP 1e, D-746): the number names the business or us, never the
            # person who heard the notice, so there is nobody to file it about.
            unattributable = (
                await session.execute(
                    text(
                        "SELECT caller_id_hidden OR forwarding_test_id IS NOT NULL FROM calls "
                        "WHERE id = :cid AND tenant_id = :tid"
                    ),
                    {"cid": call_id, "tid": tenant_id},
                )
            ).scalar()
            if unattributable:
                return False
        return await record_recording_notice(
            session,
            tenant_id=tenant_id,
            call_id=call_id,
            phone_e164=caller,
            evidence={
                "notice_turn_idx": str(spoken_at),
                # A PREFIX OF A HASH, not the sentence. It identifies WHICH configured
                # line was matched — so a client who later edits the notice can see that
                # this artefact was written against a different one — without putting the
                # wording, or anything derived far enough to reconstruct it, in a column
                # the subject-access export reads back.
                "notice_line_sha256_prefix": sha256(said.encode("utf-8")).hexdigest()[:16],
            },
        )


#: The scripts a call may have spoken: its agent's live body, and the script of the inbound
#: line or campaign (its own dial or its Test call) that placed it (D-1003).
_SPOKEN_SCRIPTS_SQL: Final = (
    "SELECT (SELECT pv.body FROM prompt_versions pv "
    "  WHERE pv.id = COALESCE(a.live_prompt_id, a.system_prompt_id)), "
    "(SELECT o.name FROM organizations o WHERE o.id = c.tenant_id), a.name, "
    "(SELECT l.script FROM inbound_lines l WHERE l.id = c.inbound_line_id), "
    "(SELECT g.script FROM campaigns g WHERE g.id = c.campaign_id "
    "  OR (c.campaign_id IS NULL AND c.id = ANY (g.test_call_ids)) LIMIT 1) "
    "FROM calls c JOIN agents a ON a.id = c.agent_id "
    "WHERE c.id = :cid AND c.tenant_id = :tid"
)


async def _spoken_scripts(tenant_id: UUID, call_id: UUID) -> tuple[str, str, list[str]]:
    """The call's agent's name, its business's name, and each script it may have spoken,
    compiled as the engine is given it."""
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(text(_SPOKEN_SCRIPTS_SQL), {"cid": call_id, "tid": tenant_id})
        ).first()
    if row is None:
        return "", "", []
    agent_body, business, agent, *holder_scripts = row
    bodies = [str(agent_body)] if agent_body else []
    for raw in holder_scripts:
        if raw:
            bodies.append(compile_call_script(CallScript.model_validate(raw)))
    return str(agent or ""), str(business or ""), bodies


async def _woven_notices(tenant_id: UUID, call_id: UUID) -> tuple[SaidNotices, ...]:
    """The words each script this call may have opened with weaves its notices into (D-971),
    in the taught form the engine speaks them (`said_notices`), both openings of each.

    The engine speaks those words INSTEAD of the stored sentence (`engine.join_first_words`
    drops the sentence while the opening holds them), so scoring the transcript against the
    stored sentence alone read every such call as "disclosure not played". Accepting a
    script's woven words is safe because the writer returns only words that say the notice,
    never a word match ("not recorded" holds the word and says none)."""
    _agent, business, bodies = await _spoken_scripts(tenant_id, call_id)
    found = (
        said_notices(body, business=business, placed=placed)
        for body in bodies
        for placed in (False, True)
    )
    return tuple(said for said in found if said != NONE_SAID)


def notice_spoken(
    turns: Sequence[TranscriptTurn], *, notice_line: str, woven: Sequence[str] = ()
) -> bool | None:
    """`disclosure_spoken` against the stored sentence, or any of the words woven into the
    opening to say the same notice. An empty `notice_line` (the switch off) stays None: a
    notice nobody asked for is certified by nothing."""
    verdict = disclosure_spoken(turns, disclosure_line=notice_line)
    if verdict is False and any(
        words.strip() and disclosure_spoken(turns, disclosure_line=words) is True for words in woven
    ):
        return True
    return verdict


async def _record_disclosure(tenant_id: UUID, call_id: UUID, spoken: bool | None) -> None:
    """Write `calls.disclosure_played` — the column three surfaces render and nothing
    wrote (P3.3).

    A NULL VERDICT IS STILL WRITTEN, and writing `None` over a previous `True` is the
    behaviour we want on a re-run: the pipeline is re-runnable by design (TRD §8), and if
    a second pass sees no transcript then the evidence for the first pass's answer is
    gone too. A verdict that could only ever move towards `True` would be a compliance
    field that ratchets, which is the shape of a field that stops meaning anything.
    """
    async with tenant_session(tenant_id) as session:
        await session.execute(
            text(
                "UPDATE calls SET disclosure_played = :played, updated_at = now() "
                "WHERE id = :cid AND tenant_id = :tid"
            ),
            {"played": spoken, "cid": call_id, "tid": tenant_id},
        )


#: When a call happened, for ordering one caller's calls. A call row with no known time
#: sorts as the LATEST (and never as the earliest), which is what the upsert did before it
#: ordered anything: an unknown time must not stop a call from being filed as the newest.
_CALL_AT = "(SELECT COALESCE(c.started_at, c.created_at) FROM calls c WHERE c.id = {ref})"

#: Is the call being filed (`EXCLUDED`) at least as recent as the lead's current last call?
_LEAD_CALL_IS_LATEST = (
    "(leads.last_call_id IS NULL OR leads.last_call_id = EXCLUDED.last_call_id "
    "OR COALESCE("
    + _CALL_AT.format(ref="EXCLUDED.last_call_id")
    + ", 'infinity'::timestamptz) >= COALESCE("
    + _CALL_AT.format(ref="leads.last_call_id")
    + ", '-infinity'::timestamptz))"
)

#: Is the call being filed strictly earlier than the lead's recorded first call?
_LEAD_CALL_IS_EARLIEST = (
    "(COALESCE("
    + _CALL_AT.format(ref="EXCLUDED.first_call_id")
    + ", 'infinity'::timestamptz) < COALESCE("
    + _CALL_AT.format(ref="leads.first_call_id")
    + ", '-infinity'::timestamptz))"
)

#: Has this call already been filed against this lead? Its `call` timeline event is written
#: in the same transaction as the count, so it is the durable once-per-call marker. The
#: `last_call_id` arm keeps a re-run of the latest call idempotent for a lead whose event
#: predates that marker.
_LEAD_CALL_FILED = (
    "(leads.last_call_id IS NOT DISTINCT FROM EXCLUDED.last_call_id OR EXISTS ("
    "SELECT 1 FROM lead_events e WHERE e.lead_id = leads.id AND e.type = 'call' "
    "AND e.payload->>'call_id' = :cid_text))"
)


async def _campaign_contact_name(session: Any, *, campaign_id: Any, phone: str) -> str | None:
    """The name the client's campaign list gives this number, or None."""
    name = (
        await session.execute(
            text(
                "SELECT name FROM campaign_contacts WHERE campaign_id = :camp "
                "AND phone_e164 = :phone"
            ),
            {"camp": campaign_id, "phone": phone},
        )
    ).scalar()
    return str(name).strip() or None if name is not None else None


async def _upsert_lead(
    tenant_id: UUID,
    agent_id: UUID,
    call_id: UUID,
    snapshot: ExecutionSnapshot,
    *,
    direction: str,
    data: dict[str, Any],
    schema_version: int,
    outcome: OutcomeTag | None = None,
    reading: ExtractionOutput | None = None,
    business_move: LeadMove | None = None,
) -> UUID | None:
    """One lead per (tenant, phone, agent). A second call from the same number updates
    the lead and flips `is_repeat_caller` — that flag is what makes the repeat-caller
    context injection (FLOWS §3) possible later.

    THE LEAD'S PHONE IS THE OTHER PARTY: the caller on inbound, the recipient on
    outbound. Keying on the wrong end would file every outbound call under our own
    number and collapse a tenant's whole CRM into one lead.

    A RE-RUN IS NOT A SECOND CALL, WHICHEVER CALL IS RE-RUN. The pipeline is re-runnable
    by design (TRD §8), and a replay that invented a returning customer would put the
    repeat-caller context injection (FLOWS §3) in front of a first-time caller. A call is
    counted once: the `call` timeline event below is written once per call in this same
    transaction, so its presence is the record that this call was already filed.
    `last_call_id` alone cannot answer that — it recognises only a re-run of the caller's
    MOST RECENT call, and a re-drive of an earlier one would count as a third.

    AND THE LEAD MOVES FORWARD IN CALL TIME, NOT IN PIPELINE TIME. Pipelines finish out of
    order (a re-drive days later, an earlier call stalled on a vendor fetch), so the call
    that last WROTE is not necessarily the latest call. `_LEAD_CALL_IS_LATEST` decides
    whether this call's answers win the merge, its schema version stands and it becomes
    `last_call_id`; an older call only fills the fields the newer ones left unanswered.
    """
    caller = _party_e164(snapshot.from_e164 if direction == "inbound" else snapshot.to_e164)
    if not caller:
        return None
    lead_id = uuid7()
    async with tenant_session(tenant_id) as session:
        call_row = (
            await session.execute(
                text(
                    "SELECT c.trial_call OR c.paid_test_call, c.campaign_id, "
                    "c.forwarding_test_id IS NOT NULL, "
                    "c.caller_id_hidden, a.purpose, c.goal_reached FROM calls c "
                    "LEFT JOIN agents a ON a.id = c.agent_id "
                    "WHERE c.id = :cid AND c.tenant_id = :tid"
                ),
                {"cid": call_id, "tid": tenant_id},
            )
        ).first()
        if call_row is not None and call_row[2]:
            # Our own forwarding test arriving is no caller (D-746).
            return None
        if call_row is not None and call_row[3]:
            # The network showed the client's own number: the lead is the call-back number
            # the caller gave, or nobody (D-746). Filing it under the business's own number
            # would make every such caller one lead and ring the business on a call back.
            caller = _party_e164(callback_number(data))
            if not caller:
                return None
        trial = bool(call_row[0]) if call_row else False
        # A campaign call's person was named on the client's list, and the dial greeted
        # them by it; the lead takes that name before any name the call heard, as a name
        # from a lead source does (the merge below never replaces one already held).
        listed = (
            await _campaign_contact_name(session, campaign_id=call_row[1], phone=caller)
            if call_row is not None and call_row[1] is not None
            else None
        )
        source = _lead_source(
            direction=direction,
            trial=trial,
            campaign=call_row is not None and call_row[1] is not None,
        )
        # The lead as it stood before this call, locked, so a call that only fills a field
        # (a name, a captured detail, the real source after test calls) is a `lead.updated`
        # like any other change, and a re-run that changes nothing is not.
        prior = (
            await session.execute(
                text(
                    "SELECT name, data, source FROM leads WHERE tenant_id = :tid "
                    "AND phone_e164 = :phone AND agent_id = :aid FOR UPDATE"
                ),
                {"tid": tenant_id, "phone": caller, "aid": agent_id},
            )
        ).first()
        row = (
            await session.execute(
                text(
                    "INSERT INTO leads (id, tenant_id, agent_id, phone_e164, name, source, "
                    "status, data, schema_version, first_call_id, last_call_id, call_count, "
                    "is_repeat_caller, created_at, updated_at) VALUES (:id, :tid, :aid, :phone, "
                    ":name, :source, 'new', CAST(:data AS jsonb), :ver, :cid, :cid, 1, false, "
                    "now(), now()) "
                    "ON CONFLICT (tenant_id, phone_e164, agent_id) DO UPDATE SET "
                    f"  data = CASE WHEN {_LEAD_CALL_IS_LATEST} "
                    "    THEN leads.data || EXCLUDED.data ELSE EXCLUDED.data || leads.data END, "
                    f"  schema_version = CASE WHEN {_LEAD_CALL_IS_LATEST} "
                    "    THEN EXCLUDED.schema_version ELSE leads.schema_version END, "
                    # A name a call heard only fills a lead that has none. The one it
                    # already has came from a lead source, the client or an earlier call,
                    # and a mishearing must not silently replace it; a different name
                    # heard stays in `data` as this call's captured "Name", where the
                    # client sees it and can rename the lead.
                    "  name = COALESCE(leads.name, EXCLUDED.name), "
                    f"  last_call_id = CASE WHEN {_LEAD_CALL_IS_LATEST} "
                    "    THEN EXCLUDED.last_call_id ELSE leads.last_call_id END, "
                    f"  first_call_id = CASE WHEN {_LEAD_CALL_IS_EARLIEST} "
                    "    THEN EXCLUDED.first_call_id ELSE leads.first_call_id END, "
                    f"  call_count = leads.call_count + (NOT {_LEAD_CALL_FILED})::int, "
                    # A TEST CALL NEVER MAKES A REPEAT CALLER (founder decision 7), in
                    # either position: a test call is not a return, and a real call after
                    # test calls is the caller's first real one. Counted from the lead's
                    # own non-test calls rather than `call_count`, which counts both.
                    "  is_repeat_caller = leads.is_repeat_caller OR (NOT :trial "
                    f"    AND NOT {_LEAD_CALL_FILED} AND EXISTS (SELECT 1 FROM calls pc "
                    "    WHERE pc.lead_id = leads.id AND NOT (pc.trial_call OR pc.paid_test_call) "
                    "    AND pc.id <> :cid)), "
                    # A lead first met on a test call takes its real source from its first
                    # real call; any other source is how the lead came and never changes.
                    "  source = CASE WHEN leads.source = 'test_call' "
                    "    AND EXCLUDED.source <> 'test_call' THEN EXCLUDED.source "
                    "    ELSE leads.source END, "
                    "  updated_at = now() "
                    "RETURNING id, name, data, source"
                ),
                {
                    "id": lead_id,
                    "tid": tenant_id,
                    "aid": agent_id,
                    "phone": caller,
                    "name": listed or data.get("name") or data.get("caller_name"),
                    "source": source,
                    "trial": trial,
                    "data": _json(data),
                    "ver": schema_version,
                    "cid": call_id,
                    "cid_text": str(call_id),
                },
            )
        ).first()
        resolved_id = UUID(str(row[0])) if row else None
        # Our freshly minted id came back only when this statement inserted the lead; a
        # conflict keeps the existing row's id, so a re-run of the same call is never new.
        created = resolved_id == lead_id
        if resolved_id is not None:
            await session.execute(
                text(
                    "UPDATE calls SET lead_id = :lid, updated_at = now() "
                    "WHERE id = :cid AND tenant_id = :tid"
                ),
                {"lid": resolved_id, "cid": call_id, "tid": tenant_id},
            )
            await session.execute(
                text(
                    "INSERT INTO lead_events (id, tenant_id, lead_id, type, payload, actor, "
                    "created_at, updated_at) SELECT :id, :tid, :lid, 'call', "
                    "CAST(:payload AS jsonb), 'system', now(), now() "
                    "WHERE NOT EXISTS (SELECT 1 FROM lead_events WHERE lead_id = :lid "
                    "AND type = 'call' AND payload->>'call_id' = :cid)"
                ),
                {
                    "id": uuid7(),
                    "tid": tenant_id,
                    "lid": resolved_id,
                    "cid": str(call_id),
                    "payload": _json({"call_id": str(call_id), "status": snapshot.status}),
                },
            )
            # The call back booked on this call belongs to this lead (F-7). Booked during
            # the call, before the lead existed, so it was written without one.
            await session.execute(
                text(
                    "UPDATE scheduled_callbacks SET lead_id = :lid, updated_at = now() "
                    "WHERE lead_id IS NULL AND source_call_id = :cid"
                ),
                {"lid": resolved_id, "cid": call_id},
            )
            connected = snapshot.status == "completed"
            goal_reached = call_row[5] if call_row is not None else None
            target = after_call_status(
                outcome=outcome,
                connected=connected,
                callback_requested=reading.callback_requested if reading else False,
                sentiment=reading.sentiment if reading else None,
                purpose="support" if call_row is not None and call_row[4] == "support" else "sales",
                business_move=business_move,
                goal_reached=goal_reached,
            )
            told = False
            if target is not None:
                told = await _advance_lead_status(
                    session, resolved_id, target, call_id=call_id, announce=not created
                )
            if (
                connected
                and target is not None
                and not created
                and goal_reached == "no"
                and outcome != "hung_up_early"
            ):
                # A caller who hung up within the first exchange said too little to undo a
                # goal an earlier call reached.
                told = (
                    await _withdraw_goal_stage(session, resolved_id, target, call_id=call_id)
                    or told
                )
            filled = prior is not None and row is not None and tuple(prior) != tuple(row[1:4])
            if not created and filled and not told:
                # One `lead.updated` per call: a status move above already sent it, with
                # the filled fields in the same row.
                await emit_lead_updated(session, [resolved_id])
            if created:
                # After the status move, so the client's CRM hears of the lead once, as it
                # stands at the end of the call that brought it (D-841).
                await emit_lead_created(session, [resolved_id])
    return resolved_id


def _lead_source(*, direction: str, trial: bool, campaign: bool) -> str:
    """How a lead came to us, from the call that created it (`crm/models.LEAD_SOURCES`).

    `test_call` for a test call, a free trial's or a paying owner's own (founder decision 7,
    D-859), `campaign` only for a
    campaign dial, `outbound_call` for any other call we placed (a call back, the "call
    this lead" button). It used to be `campaign` for every outbound call (F-7)."""
    if trial:
        return "test_call"
    if direction == "inbound":
        return "inbound_call"
    return "campaign" if campaign else "outbound_call"


#: The quantum `usage_events.qty` stores at, read off the column.
_QTY_Q: Final = Decimal(1).scaleb(
    -(cast("Numeric[Decimal]", UsageEvent.__table__.c.qty.type).scale or 0)
)


def _ledger_minutes(duration_s: Decimal) -> Decimal:
    """A call's measured minutes at the scale `usage_events.qty` stores them.

    Rounded HERE, before a leg is divided by it, so `unit_cost_paid` is struck against the
    quantity the row actually holds. Dividing by the exact 0.78333… minutes of a 47-second
    call and letting the column round the qty to 0.7833 afterwards put two roundings into
    `qty * unit_cost_paid`: a ₹2.50 minute leg read back as ₹2.4999. With the qty rounded
    first only the price's own rounding is left, which is at most half a quantum per unit
    of qty.
    """
    return (duration_s / Decimal(60)).quantize(_QTY_Q, rounding=ROUNDING)


def _unit_price(leg_inr: Decimal | None, qty: Decimal) -> Decimal | None:
    """A leg's cost expressed per unit of `qty` — NUMERIC throughout (hard rule 7).

    `qty == 0` (a completed call the engine reports as zero-length) would make the
    division undefined, so the leg cost is kept whole on the row.

    **WHAT THAT DOES AND DOES NOT BUY, because this line used to claim more than it
    delivers.** It said "the money never silently disappears from the ledger", and the
    value is indeed on the row — but every READER of this column multiplies it by `qty`
    (`billing.margin_for_tenant`, `_tier_totals`, the invoice lines), so at `qty == 0` the
    leg contributes nothing to any of them. Measured on a zero-duration call charged
    ₹1.0000: the three duration-priced legs vanish and `SUM(qty * unit_cost_paid)`
    reconstructs ₹0.20, while `spend_state.spend_used` — which takes `cost.total_inr`
    directly, not the rows — records the full ₹1.0000. `billing.service._spend_used` has
    always described this correctly ("a zero-duration call reads a few paise lighter");
    this docstring contradicted it, which is the one thing two accounts of the same money
    must never do. `pipeline_partial_failure_test` now pins the arithmetic so the gap is a
    measured, cited number rather than either claim.

    It is not closable from the WRITE side: the ledger's shape is `qty * unit`, and a
    zero-length call has a real leg cost and genuinely zero seconds. Writing `qty = 1`
    would bill the client a second that never happened — `usage_summary` reads minutes off
    `telephony_s.qty` — which is the worse of the two errors. The closable half is a
    reader that treats a zero-qty row as a whole-leg row, and that lives in
    `apps/api/billing`.

    THE QUANTUM AND THE MODE ARE IMPORTED, not spelled here, and that is the fix rather
    than the tidying it looks like. This line was `quantize(Decimal("0.0001"))` with no
    mode, so it took the ambient `decimal` context — ROUND_HALF_EVEN by default, and
    mutable process-wide by any library in the image. It is the WRITE path for
    `unit_cost_paid`, so it was the one money rounding in the tree that did not follow the
    doctrine `billing.service.to_paise` states in full ("passed EXPLICITLY, never
    inherited"). Reachable, not theoretical: a ₹0.0180 telephony leg over a 360-second
    call is exactly ₹0.00005/second, which half-even stored as ₹0.0000 — the whole leg
    rounded out of the margin panel. (This sentence used to add "and out of a closed
    month's `spend_used`". That reader retired at P1.3: the CLIENT's closed-month figure
    is `calling_revenue_inr`, priced off MINUTES at their own rate, and never touches
    `unit_cost_paid`. The affected surfaces are `margin_for_tenant` and `tier_usage` —
    ours, not theirs.)
    """
    if leg_inr is None:
        return None
    if qty <= 0:
        return leg_inr
    return (leg_inr / qty).quantize(MONEY_Q, rounding=ROUNDING)


def _billable_seconds(snapshot: ExecutionSnapshot, *, tenant_id: UUID, call_id: UUID) -> Decimal:
    """This call's duration as a quantity we are willing to put on a ledger.

    **A NEGATIVE DURATION IS NOT A DURATION, AND IT USED TO REACH THE MONEY PATH.**
    `ExecutionSnapshot.duration_s` is `int | None` with no floor, and a vendor adapter
    builds it from whatever number the vendor sent — so a vendor's
    `-1` "unknown" sentinel, or a duration derived from two clocks that disagree, arrives
    here as a real number and is multiplied through everything.

    Measured on this tree before the guard existed, on a tenant with ₹120.96 already
    accrued for the month (`tests/negative_duration_test.py` is the reproduction):

        _meter(..., duration_s=-1)
          -> psycopg.errors.CheckViolation: new row for relation "spend_state"
             violates check constraint "ck_spend_state_billed_inr_nonnegative"

    Two things in that are worth stating because neither is obvious.

    * **The increment really is negative.** `month_increment` prices the month
      with the call and without it; taking seconds AWAY makes `after < before`, so the
      call's contribution is below zero and the month's counter is asked to go
      backwards. Every other path into that function is monotone — adding minutes can
      only raise a month's overage, whichever rung they land on — so the constraint
      had never been reachable and the abort had never been seen.
    * **The accumulated total staying positive does NOT save it.** PostgreSQL evaluates
      a CHECK against the row an `INSERT ... ON CONFLICT DO UPDATE` PROPOSES, before the
      conflict is arbitrated, so `billed_inr = -0.16` fails even though the update it
      would have become is `120.96 - 0.16`. Measured against this pg16 rather than
      recalled:

          INSERT INTO t VALUES (1, -5) ON CONFLICT (k) DO UPDATE SET v = t.v + EXCLUDED.v;
          ERROR:  new row for relation "t" violates check constraint "t_v_check"
          DETAIL:  Failing row contains (1, -5).

    The abort takes the WHOLE metering transaction with it, so the call ends up with no
    usage rows, no wallet debit and no counters — and every ARQ retry hits the same
    constraint, so it never recovers on its own. A vendor field we do not control must
    not be able to do that.

    **It is clamped to zero rather than refused, and the call still meters.** Zero is
    the already-designed answer for "this call has a real leg cost and no countable
    seconds" — `_unit_price` keeps the leg whole at `qty <= 0` and the client is billed
    for no minutes, which is the client-favourable direction. Refusing to meter at all was the
    alternative and it is worse in exactly the way P1.2 describes: a completed call with
    no usage artefact is one the reconciliation poller calls `settled` and never
    revisits.

    The `alert()` is what stops that being silent. A negative duration is the adapter
    and the vendor disagreeing about a payload — the same class as
    `call_billable_without_cost` above, so it is announced the same way, with ids only
    (hard rule 6).
    """
    seconds = Decimal(snapshot.duration_s or 0)
    if seconds >= 0:
        return seconds
    alert(
        "WORKER_TERMINAL",
        "call_duration_negative",
        detail=(
            "the engine reported a negative call duration: metered the call at zero "
            "seconds so its leg costs still land, billed the client for no minutes, and "
            "left the month's counters alone. Check the adapter's duration key against a "
            "live payload (pilot gate 7)."
        ),
        call_id=str(call_id),
        tenant_id=str(tenant_id),
        # The value itself, because it is the one fact an operator needs to tell a
        # sentinel (`-1`) apart from a clock-skew subtraction, and it is not PII.
        duration_s=str(snapshot.duration_s),
    )
    return Decimal(0)


# THERE IS NO `_ist_month` HERE ANY MORE, and its removal is a money fix rather than a
# tidy-up. It read `(moment + timedelta(hours=5, minutes=30)).strftime("%Y-%m")`, which is
# the right arithmetic ONLY for a moment expressed in UTC — `strftime` renders the instant's
# own naive fields, so a value already carrying +05:30 got shifted a second time. Nothing
# guarantees UTC: an adapter parses `ended_at` with `datetime.fromisoformat` and PRESERVES
# whatever offset the vendor sent, and a vendor serving India may send +05:30. A call at
# 23:00 IST on the last of the month was therefore counted into the NEXT month's
# `spend_state` while its own `usage_events` row — read back through
# `billing.service._IST_MONTH`, which goes via `timestamptz` and is correct — sat in the
# right one. `billing.plans.ist_billing_month` is the one spelling, converts properly for
# any aware instant, and refuses a naive one instead of billing a month it guessed.
# (`tests/billing_month_ordering_test.py` and `tests/one_billing_month_spelling_test.py`
# are the two halves that keep it that way.)


# --- the spend cap ------------------------------------------------------------
#
# `spend_state.capped` is the ONLY cap anything enforces: `compliance.check_dispatch`
# reads that boolean and refuses every outbound call while it is true. Until this
# statement set it, `plans.hard_cap_min` and `plans.hard_cap_spend` were reported by the
# usage panel and the admin console and enforced by NOTHING — a runaway campaign would
# have burned straight through both ceilings.
#
# The flag is computed in the SAME statement that accumulates the counters, from the
# totals that statement is storing. A separate read-then-write would let two calls
# finishing at once each see a pre-cap total and neither arm the cap.
#
# KNOWN RESIDUAL, and it is not fixable from here: this statement moves the flag only
# when a call is METERED. A tenant whose traffic is entirely outbound is capped in July,
# refused every dial in August, meters nothing, and therefore never rolls over — the
# rollover below only fires if some call completes. Inbound used to save most tenants
# — the gate was outbound-only, so inbound still metered — and since 8 Sep 2026 it does
# not: an inbound call on an exhausted prepaid wallet still writes `usage_events` and
# still moves these counters, but a client whose agents have gone silent is not receiving
# many of those either. A campaign-only client was always stuck.
# The durable fix is a month-aware READ in `compliance.spend_capped` — `capped AND
# month = billing.current_billing_month()` — so a stale month stops being a cap on its
# own; that read exists.
#
# THIS IS NO LONGER THE ONLY WRITER. `billing/caps.py::apply_client_caps` also writes
# the flag, because a client lowering their own cap has to stop the next dial rather
# than the dial after the next call happens to meter. It writes ONLY the flag, only for
# the current billing month, and from the counters this statement maintains — and both
# read one shared definition of "over cap" (`billing.caps.over_cap_sql`) rather than
# each carrying a copy, which is what stops the two from ever disagreeing.
#
# WHOSE CEILING. `caps` now resolves the EFFECTIVE cap — `LEAST(hard_cap_*,
# client_cap_*)` — so the ceiling the admin agreed and the one the client set for
# themselves both bind, and the stricter wins. The CTE body is imported, not restated,
# for the same reason.


# HOW ONE CALL MOVES ONE COUNTER, in the only three directions a call's month can sit
# relative to the month the row is already counting. Written ONCE and applied to each
# column, where it used to be three near-identical string literals differing only in a
# column name — the shape a fourth column silently gets wrong.
#
# **THE `ELSE` BRANCH IS THE FIX.** It used to be `EXCLUDED.<column>`, i.e. "any month
# that is not this one REPLACES the totals", which is right when the new month is LATER
# and destructive when it is EARLIER. A call that settles late — the reconciliation
# poller's 30-minute window straddling midnight IST on the 1st, an ARQ retry ladder
# crossing it, a vendor that takes minutes to price a call (`engine.py`) — arrives
# carrying LAST month's stamp, and the old rule handed it the whole row: this month's
# minutes, this month's supplier spend, this month's billed rupees and the `capped` flag
# were all replaced by that one call's, and `month` went backwards with them. A tenant one
# call short of their ceiling got a fresh month's headroom out of a call they had already
# made, and `compliance.spend_capped` then read the rolled-back month as no cap at all.
#
# So a closed month's call leaves the counters alone. Its money is NOT lost — `usage_events`
# is the ledger and it has the row (that is what every invoice and every panel reads);
# what it may not do is move a ceiling for a month it does not belong to. `spend_state`
# holds ONE month by construction (PK `tenant_id`, no history), so there is no other
# honest answer available to it.
#
# The comparison is a plain text one because `YYYY-MM` sorts chronologically as a string:
# both operands are the same fixed shape, so the ordering reduces to a digit comparison
# and no collation reorders digits. It is the same assumption `caps.read_spend_counters`
# already makes when it compares the stamp for equality.
def _accumulate(column: str) -> str:
    return (
        f"CASE WHEN spend_state.month = EXCLUDED.month "
        f"THEN spend_state.{column} + EXCLUDED.{column} "
        f"WHEN spend_state.month < EXCLUDED.month THEN EXCLUDED.{column} "
        f"ELSE spend_state.{column} END"
    )


_ACC_MINUTES = _accumulate("minutes_used")
# OUR supplier cost, which stays the margin panel's.
_ACC_SPEND = _accumulate("spend_used")
# The CLIENT's currency, accumulated beside ours (P1.3). `spend_used` is what the engine
# charged us; this is what the client owes and is what the cap below is compared against.
# A client's allowance does not carry into the next month any more than their minutes do.
_ACC_BILLED = _accumulate("billed_inr")


_SPEND_STATE_UPSERT = f"""
WITH caps AS ({CAPS_CTE})
INSERT INTO spend_state (
    tenant_id, month, minutes_used, spend_used, billed_inr, capped, created_at, updated_at
)
SELECT
    CAST(:tid AS uuid), CAST(:month AS text),
    CAST(:minutes AS numeric), CAST(:spend AS numeric), CAST(:billed AS numeric),
    -- THE CAP IS COMPARED AGAINST THE CLIENT'S NUMBER, not ours. It used to read
    -- `:spend`, so a client who capped themselves at ₹5,000 was stopped at ₹5,000 of
    -- WHYB VOICE's supplier cost — roughly ₹20,000 of their own bill.
    {over_cap_sql("CAST(:minutes AS numeric)", "CAST(:billed AS numeric)")},
    now(), now()
ON CONFLICT (tenant_id) DO UPDATE SET
    minutes_used = {_ACC_MINUTES},
    spend_used = {_ACC_SPEND},
    billed_inr = {_ACC_BILLED},
    -- Recomputed, never carried: on a month rollover the counters above reset, and a
    -- flag left at its old value is a tenant capped in July who can never dial in
    -- August — the counters would read one minute used and the gate would still refuse.
    capped = {over_cap_sql(_ACC_MINUTES, _ACC_BILLED)},
    -- Never backwards: `GREATEST` is the month half of the same rule `_accumulate`
    -- applies to the totals, so a late call from a closed month cannot re-stamp the row
    -- with a month that has already ended. It is also what makes the RETURNING below a
    -- usable answer to "did this call count".
    month = GREATEST(spend_state.month, EXCLUDED.month),
    updated_at = now()
RETURNING minutes_used, billed_inr, (SELECT cap_min FROM caps), (SELECT cap_spend FROM caps),
          month
"""
# RETURNING carries the alarm (see `announce_cap_headroom`), and it carries the totals
# AFTER this call rather than the crossing itself because the crossing needs both sides:
# the totals BEFORE are `returned - this call's delta`, which holds on all four paths —
# the insert (before = 0), the accumulate (before = the running total), the month
# rollover, where `_ACC_*` returns the EXCLUDED value and the subtraction gives 0 (exactly
# right for a month that just started), and the closed-month call, where the delta the
# caller subtracts is ZERO because nothing was applied.
#
# **`month` IS ON THE RETURNING FOR THAT LAST PATH, and it is the ONLY honest way to ask.**
# `EXCLUDED` is not referencable from a RETURNING clause — Postgres 16 answers "invalid
# reference to FROM-clause entry for table \"excluded\"", measured against this database
# rather than recalled — so the statement cannot hand back the branch it took directly.
# What it CAN hand back is the row's month afterwards, and because `GREATEST` never moves
# it backwards, `returned_month == :month` is precisely "this call's month is the one
# being counted, so its totals went in". Re-deriving that in Python from a second read of
# `spend_state` would be a second copy of the rule, which is how the caller and the
# statement start to disagree about one write.
#
# Postgres returns the NEW row from an `ON CONFLICT DO UPDATE`, and a CTE is visible in
# `RETURNING`, so the ceilings come back from the same `caps` the flag was computed
# against — reading `plans` a second time could land on a different row and announce
# against a ceiling the flag was not judged by.
# (postgresql.org/docs/16/sql-insert.html — "the ... RETURNING ... row values are those of
# the inserted or updated row".)


def _metered_by_attested_minute(snapshot: ExecutionSnapshot) -> bool:
    """An engine that reports no cost and is priced per billed minute instead (D-678)."""
    return snapshot.billable_ready and snapshot.engine in ATTESTED_MINUTE_ENGINES


def _owes_usage(snapshot: ExecutionSnapshot) -> bool:
    """Does metering owe this execution a usage row? One answer for the stage and the
    reconciliation probe, so the two cannot disagree about which calls are metered."""
    return snapshot.cost is not None or _metered_by_attested_minute(snapshot)


#: `meta.kind` of the row standing for a phone leg whose length the phone company never told us:
#: no cost, so the money boards count it as not priced rather than free.
_PHONE_UNHEARD_KIND: Final = "phone_leg_unheard"


def _transferred_line(snapshot: ExecutionSnapshot, caller_s: Decimal) -> TransferredLine | None:
    """The legs of a call a person took on our own account's line (D-1097), or None. The client
    is billed the caller's whole leg, as on a line the engine rents us; this is what the part
    after the engine left costs us. A person who was reached for a time nobody stated is
    costed at the longest it can have been: the rest of the caller's leg.

    The business's own phone, rung in our loop's place, is the same two legs with the client billed
    for none of them. One nobody stated a time for is not guessed at (`_PHONE_UNHEARD_KIND`)."""
    leg = snapshot.handoff
    if (phone := snapshot.phone_leg) is not None:
        engine_s, earlier_s = caller_s, Decimal(0)
        if leg is not None and leg.engine_left_after_s is not None:
            engine_s = min(Decimal(leg.engine_left_after_s), caller_s)
            earlier_s = Decimal(leg.duration_s or 0)
        person_s = Decimal(phone.person_s or 0)
        line_s = Decimal(phone.caller_s) if phone.caller_s is not None else engine_s + person_s
        return TransferredLine(
            engine_s=engine_s, caller_s=max(line_s, engine_s), person_s=person_s + earlier_s
        )
    if leg is None or leg.engine_left_after_s is None:
        return None
    engine_s = min(Decimal(leg.engine_left_after_s), caller_s)
    if leg.duration_s is not None:
        person_s = Decimal(leg.duration_s)
    else:
        person_s = Decimal(0) if leg.outcome == "unreached" else caller_s - engine_s
    return TransferredLine(engine_s=engine_s, caller_s=caller_s, person_s=person_s)


async def _engine_minute_cost(
    tenant_id: UUID, call_id: UUID, snapshot: ExecutionSnapshot
) -> MinuteCost:
    """The attested-minute cost, alarmed when the rate is missing.

    UNPRICED IS NOT FREE: the rows are written with a NULL cost (`platform_inr` None), so
    the minutes are on the ledger and the gap is visible, and the alarm says which rate to
    attest. A minute without a rate should never have been sold — the publish and offer
    seams consult `billing.engine_minutes.engine_minute_is_billable` — so reaching here
    unpriced means a rate was never attested or an agent outlived its withdrawal.
    """
    at = snapshot.ended_at or datetime.now(UTC)
    seconds = _billable_seconds(snapshot, tenant_id=tenant_id, call_id=call_id)
    if snapshot.billing is not None and snapshot.billing.carrier_only:
        # No agent was on it, so the call has no length of its own; the line was still paid for.
        seconds = Decimal(snapshot.billing.billed_seconds or 0)
    transferred = _transferred_line(snapshot, seconds)
    async with tenant_session(tenant_id) as session:
        priced = await engine_minute_cost(
            session,
            engine=snapshot.engine,
            tenant_id=tenant_id,
            call_id=call_id,
            seconds=seconds if transferred is None else transferred.engine_s,
            at=at,
            carrier_only=snapshot.billing is not None and snapshot.billing.carrier_only,
            engine_agent_ref=snapshot.engine_agent_ref,
            ran_keys=snapshot.billing.keys if snapshot.billing is not None else None,
            ran_voice_plan=snapshot.billing.voice_plan if snapshot.billing is not None else None,
            transferred=transferred,
            hosted_seconds=Decimal(snapshot.hosted_s),
            voice_apart=snapshot.billing is not None and snapshot.billing.voice_apart,
        )
    if not priced.priced:
        alert(
            "WORKER_TERMINAL",
            "engine_minute_rate_unattested",
            detail=(
                f"engine={snapshot.engine} rate_key={priced.rate_key}: "
                "no attested per-minute price, so this call's minutes were metered with no "
                "cost. Attest it in the ops engine-minute panel; the margin on this call reads "
                "better than it is."
            ),
            call_id=str(call_id),
            tenant_id=str(tenant_id),
        )
    return priced


_THOUSAND: Final = Decimal(1000)


def _own_model_rows(
    model: str, usage: CallLlmUsage | None, *, tenant_id: UUID, call_id: UUID
) -> list[tuple[str, Decimal, Decimal | None]]:
    """OUR model's cost on a call that answered on our own key (D-764): the call's tokens
    (`ExecutionSnapshot.llm_usage`, which the engine counts for our own key too) per
    thousand, at the model's billable price. Google bills us directly, so nothing of this is
    in the engine's minute.

    Input Google served from its prompt cache is its own `llm_10ktok_cached_in` row at the attested
    cached rung (D-817, the call-side twin of D-816's `ai_assist_10ktok_cached_in`):
    `CallLlmUsage.cached_input_tokens` is how many of the input tokens were served from the cache,
    None when none is reported, and the input count includes them. Only when BOTH a count was
    reported and a rung is attested; otherwise every input token is priced at the input rate, which
    is what the invoice says when nothing is known to be cheaper (hard rule 7). `llm_ktok_in` is
    written either way, with the uncached remainder, because the prompt-size floor samples a call by
    that row (`billing/own_model_prompt`). A model with no billable price meters its tokens with no
    cost and alarms, as an unattested minute does; a call the engine counted no tokens for (a missed
    call, a forward, our loop's call the caller left during its opening, which reports zeros rather
    than nothing) writes nothing.

    No other row is written at a quantity of zero either: `_ROW_COST_SQL` reads a zero-qty
    row as a whole-leg row, so `llm_ktok_out` at no tokens would cost the call a thousand
    tokens' price. `llm_ktok_in` stays for the sampler when the cache served all of the
    input, at no cost, which is what an empty remainder costs.

    Logs the counts (`own_model_call_metered`) so an operator can read the in-call cache hit
    rate; the same counts are in every row's meta (`llm_input_tokens`,
    `llm_cached_input_tokens`)."""
    if usage is None or not (usage.input_tokens or usage.output_tokens):
        return []
    log.info(
        "own_model_call_metered",
        extra={
            "call_id": str(call_id),
            "tenant_id": str(tenant_id),
            "model": model,
            "output_count": usage.output_tokens,
            **cache_log_fields(
                tokens_in=usage.input_tokens or 0, cached_tokens_in=usage.cached_input_tokens
            ),
        },
    )
    tokens_out = Decimal(usage.output_tokens or 0) / _THOUSAND
    if not llm_price_is_billable(model):
        tokens_in = Decimal(usage.input_tokens or 0) / _THOUSAND
        alert(
            "WORKER_TERMINAL",
            "own_model_tokens_unpriced",
            detail=(
                f"model={model}: this call answered on our own model key and the model has no "
                "attested price, so its tokens were metered with no cost. Attest the price in "
                "the ops model-pricing panel; the margin on this call reads better than it is."
            ),
            call_id=str(call_id),
            tenant_id=str(tenant_id),
        )
        unpriced: list[tuple[str, Decimal, Decimal | None]] = [("llm_ktok_in", tokens_in, None)]
        if tokens_out:
            unpriced.append(("llm_ktok_out", tokens_out, None))
        return unpriced
    price = llm_inr_per_ktok(model)
    total_in = usage.input_tokens or 0
    cached_rate = cached_input_inr_per_unit(model) if usage.cached_input_tokens else None
    cached = min(usage.cached_input_tokens or 0, total_in) if cached_rate is not None else 0
    uncached = Decimal(total_in - cached) / _THOUSAND
    rows: list[tuple[str, Decimal, Decimal | None]] = [
        ("llm_ktok_in", uncached, price["in"] if uncached else Decimal(0))
    ]
    if tokens_out:
        rows.append(("llm_ktok_out", tokens_out, price["out"]))
    if cached:
        rows.append((LLM_CACHED_UNIT_TYPE, Decimal(cached) / CACHED_TOKENS_PER_UNIT, cached_rate))
    return rows


#: The voices priced per thousand characters as a cost of their own, not as a plan's voice.
_VOICE_SUBJECTS: Final[dict[str, CostSubject]] = {
    SARVAM_VOICE_PROVIDER: SARVAM_VOICE_SUBJECT,
    gnani_speech.PROVIDER: GNANI_VOICE_SUBJECT,
}

#: `usage_events.meta.kind` of what a provider served outside the minute
#: (`events.CallBackupUsage`). An `other` row, not
#: the leg's own unit: the ledger's unique keys admit one row per call and unit, and readers
#: of `llm_ktok_in` and `tts_kchars` sample the agent's own model and voice. Written with the
#: call's rows, under the same already-metered guard, and keyed once per backup and unit by
#: `ux_usage_events_tenant_call_backup`.
BACKUP_USAGE_META_KIND: Final = "backup_provider"

#: The unit of a backup row's `qty` (its `meta.unit`), how much of it, and its price.
_BackupRow = tuple[str, Decimal, Decimal | None]


def _backup_model_rows(used: CallBackupUsage) -> list[_BackupRow]:
    name = billed_llm_name(used.model)
    tokens_out = Decimal(used.output_tokens) / _THOUSAND
    if not llm_price_is_billable(name):
        return [
            ("ktok_in", Decimal(used.input_tokens) / _THOUSAND, None),
            ("ktok_out", tokens_out, None),
        ]
    price = llm_inr_per_ktok(name)
    cached_rate = cached_input_inr_per_unit(name)
    cached = 0 if cached_rate is None else min(used.cached_input_tokens, used.input_tokens)
    return [
        ("ktok_in", Decimal(used.input_tokens - cached) / _THOUSAND, price["in"]),
        ("10ktok_cached_in", Decimal(cached) / CACHED_TOKENS_PER_UNIT, cached_rate),
        ("ktok_out", tokens_out, price["out"]),
    ]


async def _backup_voice_price(
    session: AsyncSession, used: CallBackupUsage, *, at: datetime
) -> Decimal | None:
    """Rupees per thousand characters for a voice outside the minute, or None while nobody has
    attested one. Cartesia's is its voice price; Sarvam's and Gnani's are cost subjects of their
    own, because neither is the rung a client picks and so has no voice price row (D-629)."""
    if (subject := _VOICE_SUBJECTS.get(used.provider)) is not None:
        attested = await attested_cost(session, subject=subject, at=at)
        return None if attested is None else attested.value
    price = (await attested_tts_prices(session, at=at)).get(used.provider)
    return None if price is None else price.inr_per_1k_chars


async def _backup_rows(
    session: AsyncSession,
    used: CallBackupUsage,
    *,
    tenant_id: UUID,
    call_id: UUID,
    at: datetime,
) -> list[_BackupRow]:
    """What one backup cost us at the price an operator attested for it, or with no cost and an
    alarm where none is: there is nowhere to attest a price for the hearing backup's audio. The
    attested minute holds none of it, and the client pays the same minute whoever served it."""
    if used.component == "model":
        rows = _backup_model_rows(used)
    elif used.component == "voice":
        price = await _backup_voice_price(session, used, at=at)
        rows = [("kchars", Decimal(used.characters) / CHARS_PER_KCHAR, price)]
    else:
        rows = [("audio_min", used.audio_seconds / Decimal(60), None)]
    # A zero quantity reads as a whole leg at its unit price (`_ROW_COST_SQL`).
    rows = [row for row in rows if row[1] > 0]
    if not any(cost is None for _unit, _qty, cost in rows):
        return rows
    if used.component == "voice":
        alert(
            "WORKER_TERMINAL",
            "backup_voice_unpriced",
            detail=(
                f"the {used.provider} voice spoke on this call outside what its minute covers, and "
                "no price per 1,000 characters is attested for it, so its characters were "
                "metered with no cost. Attest it on the ops attested-rates panel from the "
                "provider's invoice; the margin on this call reads better than it is."
            ),
            call_id=str(call_id),
            tenant_id=str(tenant_id),
        )
    else:
        alert(
            "WORKER_TERMINAL",
            "own_model_tokens_unpriced",
            detail=(
                f"{used.component} backup {used.provider}/{used.model} served part of this call "
                "on our own key and has no attested price, so what it used was metered with no "
                "cost. The margin on this call reads better than it is."
            ),
            call_id=str(call_id),
            tenant_id=str(tenant_id),
        )
    return rows


def _engine_minute_voice_tier(
    engine: str, rate_key: str, *, tenant_id: UUID, call_id: UUID
) -> VoiceTier:
    """The client rung for a call on an engine priced by attested minute (D-681).

    A rate key that is not sold (a rate withdrawn from offer under a live agent) still bills — the
    call happened — at the CLEAR rung, the cheaper one: a call we cannot place on a sold band is
    never charged the dearer rate. Alarmed, because the agent should have been refused at publish.
    """
    tier = client_voice_tier(engine, rate_key)
    if tier is not None:
        return tier
    alert(
        "WORKER_TERMINAL",
        "engine_rate_key_not_sold",
        detail=(
            f"engine={engine} rate_key={rate_key}: this call ran on a voice band that is not "
            "on sale, so it was billed at the Clear rung. Republish the agent on a voice "
            "that is on offer."
        ),
        call_id=str(call_id),
        tenant_id=str(tenant_id),
    )
    return VALUE_VOICE_TIER


async def _call_row_began(
    session: AsyncSession, *, tenant_id: UUID, call_id: UUID
) -> datetime | None:
    """When our call row says the call began: `started_at`, else when the row was made."""
    began = await session.execute(
        text(
            "SELECT COALESCE(started_at, created_at) FROM calls "
            "WHERE id = :cid AND tenant_id = :tid"
        ),
        {"cid": call_id, "tid": tenant_id},
    )
    value = began.scalar()
    return value if isinstance(value, datetime) else None


#: Was the agent of an incoming call stopped when the call began: out of credit, held by the healer
#: (`agents.inbound_silenced_at`), or the platform in a maintenance window, which puts its message
#: on every answering agent as the drain begins and takes it off once the window has ended.
_AGENT_WAS_STOPPED_SQL: Final = (
    "SELECT EXISTS (SELECT 1 FROM calls c JOIN agents a ON a.id = c.agent_id "
    "AND a.tenant_id = c.tenant_id WHERE c.id = :cid AND c.tenant_id = :tid "
    "AND a.inbound_silenced_at <= :at) "
    "OR EXISTS (SELECT 1 FROM platform_maintenance_windows w WHERE w.draining_since <= :at "
    "AND (w.ended_at IS NULL OR w.ended_at > :at))"
)


async def _agent_was_stopped(
    session: AsyncSession, *, tenant_id: UUID, call_id: UUID, at: datetime
) -> bool:
    found = await session.execute(
        text(_AGENT_WAS_STOPPED_SQL), {"tid": tenant_id, "cid": call_id, "at": at}
    )
    return bool(found.scalar())


async def _meter(tenant_id: UUID, call_id: UUID, snapshot: ExecutionSnapshot) -> int:
    """Write the cost ledger. Append-only (hard rule 4), so the guard against a
    double-run is a pre-check, not an upsert: a compensating entry is the only fix
    after the fact.

    Returns how many `usage_events` rows it wrote — 0 on the re-run path. That number
    is the trace's evidence that a replay metered nothing, which is the property hard
    rule 4 exists to protect and the one a double-bill would violate silently.

    **THE PRE-CHECK IS UNDER `lock_call_writes`, AND IT HAS TO BE.** A read-then-write
    over money is the exact shape CLAUDE.md's concurrency rule names, and this one was
    unguarded: two overlapping runs of the post-call pipeline for one call both read "not
    metered yet" and both append. Measured, not argued — ten usage rows for a five-row
    call, and its minutes counted into `spend_state` twice, so the client is billed twice
    AND their spend cap is armed at half the real usage. `usage_events` carries an
    append-only trigger, so neither is fixable by an UPDATE.

    WHY IT WAS THOUGHT SAFE, and why that was not enough: the ARQ job id is keyed on the
    call, so two post-call jobs collapse into one while arq holds the dedupe. That is a
    real defence and it is the FIRST one, not the last — its window is `keep_result`
    (3600s), a cancelled `job_timeout = 300` job can still have a transaction in flight
    when its retry starts, and an operator replay or a lost Redis takes the dedupe away
    entirely. A Redis convention must not be the only thing standing between an
    append-only ledger and a double charge.

    AND THERE IS NOW A UNIQUE INDEX BEHIND THE LOCK. This docstring used to end "the
    index remains the better end state and is named in the report"; migration
    `b8d3f47c2a19` built it — `ux_usage_events_tenant_call_unit` on `(tenant_id,
    call_id, unit_type)`, partial on the unit types written below (`stt_min` has its own
    key, `c5e8a1f47b92`). The lock is still the mechanism and the index is the backstop,
    and the division of labour is exact: under the lock the second run reads the first
    run's rows and returns 0 before inserting anything, so the index is never reached;
    with the lock forgotten the second inserter is REFUSED rather than allowed to
    double-charge, and because everything here shares one transaction the abort takes
    the whole second metering with it. That is why no `ON CONFLICT` appears at the
    insert site — `DO UPDATE` would fire the append-only trigger and `DO NOTHING` would
    convert the conflict into silence, which on this table is worse than an abort. The
    migration argues both at length.
    """
    cost = snapshot.cost
    minute_cost: MinuteCost | None = None
    if cost is None and _metered_by_attested_minute(snapshot):
        minute_cost = await _engine_minute_cost(tenant_id, call_id, snapshot)
        cost = minute_cost.cost
    if cost is None:
        # A CALL THAT COMPLETED AND CANNOT BE PRICED IS NOT A NON-EVENT (P1.2).
        #
        # `return 0` on its own wrote no usage row, took no credit, moved no
        # `spend_state` — and `_pipeline_settled` only expects a usage artefact when
        # `snapshot.cost is not None`, so the reconciliation poller, which is D-31's
        # GUARANTEE OF RECORD, classified the call `settled` and never came back for it.
        # Every client-facing money figure derives from `usage_events` rather than from
        # `calls`, so the blast radius of the vendor spelling `total_cost` differently on
        # the live account is: every usage panel reads 0 calls / ₹0.00, every invoice
        # renders empty, no cap ever arms, no wallet is ever debited — and nothing
        # anywhere goes red. That last clause is the defect; refusing to invent a price
        # is correct and stays.
        #
        # `billable_ready` is the discriminator, and it is what makes this an alert
        # rather than noise. A snapshot that is not yet billable has no cost because the
        # engine has not finished settling it (`engine.py`: the vendor may take minutes
        # after disconnect), and the poller WILL come back for that one. A snapshot the
        # adapter has declared billable and cannot price is the adapter and the vendor
        # disagreeing about the payload, which no amount of waiting fixes.
        if snapshot.billable_ready:
            alert(
                "WORKER_TERMINAL",
                "call_billable_without_cost",
                detail=(
                    "engine reported the execution as billable and the adapter could not "
                    "read a cost from it: metered nothing, charged nothing, and the "
                    "reconciliation poller will call this call settled. Check the "
                    "adapter's cost keys against a live payload (pilot gate 7)."
                ),
                call_id=str(call_id),
                tenant_id=str(tenant_id),
            )
        return 0
    async with tenant_session(tenant_id) as session:
        await lock_call_writes(session, call_id)
        # Our forwarding test arriving on the client's number is ours to pay (D-746): one
        # absorbed row instead of the client's minute, and no wallet or spend movement.
        test_minutes = (
            minute_cost.billed_minutes
            if minute_cost is not None
            else _ledger_minutes(Decimal(snapshot.duration_s or 0))
        )
        if await meter_test_arrival(
            session,
            tenant_id=tenant_id,
            call_id=call_id,
            minutes=test_minutes,
            cost=cost.total_inr if minute_cost is None or minute_cost.priced else None,
        ):
            return 1
        tier = await plan_tier_of(session, tenant_id)
        config_row = (
            await session.execute(
                # LEFT JOIN: a call whose agent row was since removed still has to
                # meter — the voice column is only carried through for reporting now
                # (one voice quality, one rate), so an absent agent changes no price.
                #
                # `organizations` is joined for the SECOND rung of the model resolution
                # (`agents/llm_models.py`), in the SAME statement rather than a second
                # round trip: both facts describe one call at one instant, and reading
                # them apart would let an operator's edit land between them and stamp a
                # row whose two halves describe different configurations.
                text(
                    "SELECT a.tts_voice, a.llm_model, o.default_llm_model, "
                    "c.direction = 'inbound' "
                    "FROM calls c "
                    "LEFT JOIN agents a ON a.id = c.agent_id AND a.tenant_id = c.tenant_id "
                    "LEFT JOIN organizations o ON o.id = c.tenant_id "
                    "WHERE c.id = :cid AND c.tenant_id = :tid"
                ),
                {"cid": call_id, "tid": tenant_id},
            )
        ).first()
        # Unpacked ONCE. A call row that has gone missing between the pipeline reading it
        # and this statement is the same "nothing configured" the LEFT JOINs already
        # produce, so it is spelled as one absent triple rather than as a `None` guard
        # repeated at each use — three guards is three chances for one of them to answer
        # differently about the same row.
        voice_id, agent_model, organization_model, inbound = (
            config_row if config_row is not None else (None, None, None, False)
        )
        # THE RUNG A CALL IS METERED ON. There is one voice quality now (the single-tier
        # voice decision), so every call bills at the plan's BASE overage rate — a single
        # constant, `BASE_OVERAGE_RUNG`, not a per-voice choice. The old `billable_tier`
        # honesty rule (bill the cheaper rung for an unprovable premium voice) is gone
        # with the second voice it protected against. The CONFIGURED voice id is still
        # stamped below (`tts_voice`) for reporting; it no longer decides a price.
        # WHICH LANGUAGE MODEL THIS CALL RAN, recorded for exactly the reason the TTS rung
        # beside it is (D-454). A client now CHOOSES the model their agents run, the two
        # selectable models differ by 2.7x on both token legs, and both of the columns
        # that answer "which one" — `agents.llm_model` and `organizations
        # .default_llm_model` — are mutable at any moment from two screens. So the model a
        # past call ran is UNRECOVERABLE from the live rows the day after it ran, and
        # `usage_events` is append-only (hard rule 4): if the fact is not stamped at
        # metering time it cannot be back-filled by an UPDATE. Without it a month in which
        # a client switched models is one nobody can take apart afterwards, which is
        # precisely the question an unexplained Azure invoice asks.
        #
        # IT IS A CONFIGURATION READ, NOT A MEASUREMENT, and `llm_model_source` is where
        # that is said out loud, for the vendor reason that no execution payload names the
        # model that served the call
        # (`billing/rates.py`). `agent` and `organization` mean somebody chose, at that
        # level; `platform` means nobody did.
        # Recording the resolution and its level, rather than one string pretending to be
        # a measurement, is what keeps the row honest under both.
        #
        # NOT PRICED HERE, deliberately. The in-call language leg is BYOK: the engine pays
        # nothing for it and reports nothing about it, so there is no token count to put a
        # rupee against and `rates.py` says at length why inventing one would be worse than
        # the gap. This is the identifier the gap will be closed WITH, not a charge.
        #
        # Asked of the engine the call RAN on, not the one selected now: where the model is in
        # the minute's price a client's earlier choice is neither stamped nor charged.
        llm = resolve_call_model(
            snapshot.engine, agent_model=agent_model, organization_model=organization_model
        )
        # WHICH VOICE TIER THIS CALL SPOKE ON (D-547). One derivation, in `agents/voices`,
        # from the voice id the agent row carries: an agent cannot hold a Cartesia voice
        # and a Sarvam tier because the tier is not stored anywhere to disagree. An absent
        # agent row (the LEFT JOIN above) and an id the catalogue does not know are both
        # `sarvam`, which is a decision and not a fallback — Cartesia is chosen, never
        # inherited (plan §0 Q9), so the dearer tier is only ever reached by a catalogue
        # entry that says so.
        voice = voice_tier(voice_id if isinstance(voice_id, str) else None)
        if minute_cost is not None:
            # An engine that speaks its own catalogue voices (D-681): the rung comes from the
            # band publish stamped on the route row, not from `agents.tts_voice`, which names
            # one of OUR voices and is not what this engine spoke.
            voice = _engine_minute_voice_tier(
                snapshot.engine,
                minute_cost.client_rate_key or minute_cost.rate_key,
                tenant_id=tenant_id,
                call_id=call_id,
            )
        # WHICH SURCHARGE BUCKET THIS CALL'S MINUTES LAND IN (D-455). The paragraph above
        # ends "NOT PRICED HERE, deliberately ... this is the identifier the gap will be
        # closed WITH, not a charge", and that is still true of the LEG: the engine reports
        # no tokens and nothing meters the language leg's supplier cost. What D-455 prices
        # is not the leg — it is the CLIENT's upgrade, per minute, at the plan's own rate,
        # and the stamp below is what decides which minutes it applies to.
        #
        # Computed in Python here and in SQL in `billing.service._SURCHARGED_MODEL_SQL`,
        # because this call has to be placed in the same buckets the month is re-read in.
        # Both spellings are built from the same two constants in `billing/rates.py` and
        # `tests/llm_model_surcharge_test.py` runs them against each other over every
        # model x source pair — the twin exists, so it is guarded rather than trusted.
        llm_bucket = (
            llm.model
            if llm_surcharge_applies(model=llm.model, source=llm.source)
            else UNSURCHARGED_MODEL
        )
        already = (
            await session.execute(
                text(
                    "SELECT 1 FROM usage_events WHERE call_id = :cid AND tenant_id = :tid LIMIT 1"
                ),
                {"cid": call_id, "tid": tenant_id},
            )
        ).first()
        if already:
            return await _meter_what_came_late(
                session,
                tenant_id=tenant_id,
                call_id=call_id,
                snapshot=snapshot,
                own_model=minute_cost.own_model if minute_cost is not None else None,
                voice=voice,
                minute_cost=minute_cost,
            )

        duration_s = _billable_seconds(snapshot, tenant_id=tenant_id, call_id=call_id)
        transferred = _transferred_line(snapshot, duration_s)
        # The call's instant, read ONCE: the rows' `occurred_at`, the IST month the counters
        # and rates resolve at all use it. With no `ended_at`, a second clock read could fall
        # past IST midnight on the 1st and count the call into a month its own usage rows
        # are not in.
        occurred_at = snapshot.ended_at or datetime.now(UTC)
        # WAS THIS CALL ON US: asked about the instant the call STARTED (D-1013),
        # not its end and never the clock at settlement. A top-up that converts a
        # trial while the call is running does not charge that call, and an ARQ retry or the
        # reconciliation poller settling it hours later cannot either. With no engine start
        # time, the start is the end less the billed duration; with no end either, the
        # call row's own start, as `engine_minute_cost` dates a call
        # (`COALESCE(started_at, created_at)`), and never the settlement clock.
        call_started_at = (
            snapshot.started_at
            or (
                snapshot.ended_at - timedelta(seconds=float(duration_s))
                if snapshot.ended_at is not None
                else await _call_row_began(session, tenant_id=tenant_id, call_id=call_id)
            )
            or occurred_at - timedelta(seconds=float(duration_s))
        )
        on_us = await trial_covers(session, tenant_id=tenant_id, at=call_started_at)
        # A caller told that the call cannot be taken was not served by the client's agent. Our
        # cost is metered as on any call; the client's minutes are none, so nothing is charged,
        # and an account out of credit is not driven further into debt by callers it turns away.
        turned_away = snapshot.turned_away
        if turned_away is None:
            turned_away = bool(inbound) and await _agent_was_stopped(
                session, tenant_id=tenant_id, call_id=call_id, at=call_started_at
            )
        # A call a provider or our own code ended before the agent spoke is ours to pay for
        # (D-1144). What it cost us is recorded below like any other.
        unserved = snapshot.ending is not None and snapshot.ending.unserved
        client_s = Decimal(0) if turned_away or unserved else duration_s
        turns, agent_chars = await _agent_transcript(session, tenant_id=tenant_id, call_id=call_id)
        spoken_chars, spoken_source = spoken_characters(snapshot.tts_characters, agent_chars)
        meta = _json(
            {
                "engine": snapshot.engine,
                "engine_call_id": snapshot.engine_call_id,
                # The trial decision above, stamped because it is not re-derivable from
                # `occurred_at` (the call's END): every reader that splits trial from paid
                # reads it through `trials.ON_TRIAL_ROW_SQL`.
                TRIAL_COVERED_META_KEY: on_us,
                **({"turned_away": True} if turned_away else {}),
                **({"unserved": True} if unserved else {}),
                # Which count the synthesis row and the fleet counters used (`spoken_characters`).
                TTS_CHARACTERS_SOURCE_META_KEY: spoken_source,
                # The engine's own count, null when it gave none: the speaking-rate board
                # reads it so it samples the same count as the counter (`tts_speaking_rate`).
                TTS_CHARACTERS_META_KEY: snapshot.tts_characters,
                "source_currency": cost.source_currency,
                # `is not None`, NOT truthiness, on both of these. A ZERO `source_amount`
                # is a real answer — the vendor charged nothing for this execution — and
                # the falsy test wrote `null` for it, i.e. a row indistinguishable from one
                # captured before these keys existed. That difference is the whole point of
                # the keys: `billing/cost_unit.py` restates a call by scaling what the
                # ledger recorded, and it can only do that for rows whose capture-time
                # inputs are on the row. The falsy test cost nothing on a ₹5 call and the
                # audit trail on a ₹0 one.
                "source_amount": str(cost.source_amount)
                if cost.source_amount is not None
                else None,
                # The fx rate used AT CAPTURE — without it the row cannot be re-derived.
                "fx_rate": str(cost.fx_rate) if cost.fx_rate is not None else None,
                # WHICH rate that was, and WHEN it was published. A published rate reads
                # `fbil:refrates` with the source's own date; a call converted while
                # the feed was down or stale reads `configured:usd_inr_rate` with no date.
                # `fx_rate` alone cannot tell those apart, and "was this call billed off a
                # live rate?" is the first question a margin dispute asks.
                "fx_source": cost.fx_source,
                "fx_as_of": cost.fx_as_of.isoformat() if cost.fx_as_of is not None else None,
                # WHETHER THE PAYLOAD NAMED THAT CURRENCY OR WE ASSUMED IT — the same
                # distinction `CostBreakdown.currency_stated` carries, put on the row
                # because it is not re-derivable from one. `source_currency` is `USD` in
                # both cases, and which one it was is exactly what OPERATIONS §2 gate 7
                # scores ("record whether ANY currency field appears in the payload") and
                # what `runbooks/vendor-cost-unit.md` triages on. The adapter cannot be
                # asked six weeks later what it assumed.
                "currency_stated": cost.currency_stated,
                # The overage rung, recorded per row so metering can be audited by rung.
                # **THIS IS THE PLAN'S OVERAGE-RATE SLOT AND NOT A VOICE** —
                # `OVERAGE_RUNGS` in `billing/service.py` says so in as many words, and
                # the pair it names is `plans.overage_rate` / `overage_rate_second`.
                # D-547 gave the product a second VOICE, which is a different fact about
                # the same call, so it is stamped on its own key below rather than
                # re-using this one: folding the two together would re-price every
                # historical row the day the vocabulary moved, on months that are closed.
                #
                # ⚠ **THE KEY AND THE VALUE ARE FROZEN LEDGER TOKENS (D-558), AND THAT IS
                # WHY THEY STILL READ `tts_tier` / `premium` AFTER THE RENAME.**
                # `usage_events` is append-only under hard rule 4 and a database trigger
                # enforces it, so every row ever written carries these two strings and no
                # UPDATE can reach them. Stamping a new token would oblige every money
                # reader to accept both forever, and the first one that stopped would
                # re-file every closed month into `unattributed` — which `tier_usage`
                # bills at the CHEAPER rung. The constants carry the meaning instead;
                # nothing a human reads is this string.
                LEDGER_RUNG_KEY: BASE_OVERAGE_RUNG,
                "tts_voice": voice_id if isinstance(voice_id, str) else None,
                # WHICH VOICE SPOKE, and therefore which of a lot's two rates paid for
                # this call and which vendor's TTS bill it belongs to (D-547). Derived
                # from the configured voice through `agents/voices.voice_tier` — the ONE
                # derivation (plan §2.3 invariant 7) — and stamped here for the reason
                # `llm_model` beside it is: the agent's voice is mutable from two screens
                # and `usage_events` is append-only, so a fact not stamped at metering
                # time is unrecoverable the day after.
                "voice_tier": voice,
                # D-454's model choice, stamped per row for the reason argued above.
                "llm_model": (
                    minute_cost.own_model
                    if minute_cost is not None and minute_cost.own_model is not None
                    else llm.model
                ),
                "llm_model_source": llm.source,
                # An engine priced by attested minute (D-678): which rate, how many billed
                # minutes after the pulse, and the figure — or `null` when it was unpriced.
                **(
                    {
                        "engine_rate_key": minute_cost.rate_key,
                        "billed_minutes": str(minute_cost.billed_minutes),
                        "inr_per_min": str(minute_cost.inr_per_min)
                        if minute_cost.inr_per_min is not None
                        else None,
                        # The phone line alone, after a person took the call (D-1097).
                        **(
                            {
                                "line_minutes": str(minute_cost.line_minutes),
                                "line_inr_per_min": str(minute_cost.line_inr_per_min)
                                if minute_cost.line_inr_per_min is not None
                                else None,
                            }
                            if minute_cost.line_minutes
                            else {}
                        ),
                        # Where the call ran on a host paid for by the minute (D-1140).
                        **(
                            {
                                "hosted_minutes": str(minute_cost.hosted_minutes),
                                "hosted_inr_per_min": str(minute_cost.hosted_inr_per_min)
                                if minute_cost.hosted_inr_per_min is not None
                                else None,
                            }
                            if minute_cost.hosted_minutes
                            else {}
                        ),
                    }
                    if minute_cost is not None
                    else {}
                ),
                # OUR model on this call (D-764), and the tokens the engine counted for it.
                **(
                    {
                        "own_model": minute_cost.own_model,
                        "llm_input_tokens": snapshot.llm_usage.input_tokens
                        if snapshot.llm_usage
                        else None,
                        "llm_output_tokens": snapshot.llm_usage.output_tokens
                        if snapshot.llm_usage
                        else None,
                        "llm_cached_input_tokens": snapshot.llm_usage.cached_input_tokens
                        if snapshot.llm_usage
                        else None,
                        # The engine's estimate, not the provider's count: the prompt-size
                        # floor's measured p95 leaves such calls out (`billing/own_model_prompt`).
                        "llm_input_tokens_estimated": snapshot.llm_usage.input_tokens_estimated
                        if snapshot.llm_usage
                        else None,
                    }
                    if minute_cost is not None and minute_cost.own_model is not None
                    else {}
                ),
            }
        )
        # `unit_cost_paid` is a PRICE PER UNIT OF `qty`, because that is what every
        # reader does with it: `margin_for_tenant` sums `qty * unit_cost_paid`, and
        # `usage_summary` bills minutes off `telephony_s.qty`. Writing the leg TOTAL in
        # that column reported ~50x our real cost for a 95-second call and — with the
        # tts/llm rows carrying qty 0 — dropped those legs from the cost side entirely.
        minutes = _ledger_minutes(duration_s)
        # WHAT THE CLIENT IS BILLED FOR, which is not the measured minute above: whole
        # 30-second steps, rounded up (D-681). `minutes` stays the cost rows' quantity.
        client_seconds = client_billed_seconds(client_s, at=occurred_at)
        client_minutes = client_billed_minutes(client_s, at=occurred_at)
        rows: list[tuple[str, Decimal, Decimal | None]] = [
            # Every reader of the client's minutes reads this row's quantity.
            ("telephony_s", client_s, _unit_price(cost.network_inr, client_s)),
            ("platform_min", minutes, _unit_price(cost.platform_inr, minutes)),
            # Per MINUTE, not per second (D-638): a Saaras-priced leg divided per second is
            # ₹0.008333…, which NUMERIC(12,4) stores as 0.0083 — 0.4% light on every call.
            # Per minute the same charge is ₹0.5000.
            ("stt_min", minutes, _unit_price(cost.stt_inr, minutes)),
        ]
        # The engine bills TTS and LLM as leg costs with no character or token count
        # (TRD §5), so there is no quantity to price against. One unit priced at what
        # the leg actually cost keeps the money in the ledger; when the engine exposes
        # counts, qty becomes the count and the price divides by it like the rows above.
        #
        # **THAT IS THE SARVAM LEG. THE CARTESIA LEG IS NOT A LEG COST AT ALL (D-547).**
        # Bolna charges nothing for a component you bring your own key for, and their own
        # pricing page says so (plan ADDENDUM 3 §3.5) — so on a Cartesia call the figure
        # below is expected to be ₹0 and recording it would meter a real vendor bill as
        # free. What Cartesia actually charges is a MONTHLY PLAN with a character
        # allotment, so the cost of the leg is the operator-attested plan rate times the
        # characters sent to the voice (`spoken_characters`). `_tts_cost_rows` decides
        # which of the two this call is.
        rows.extend(
            await _tts_cost_rows(
                session,
                tenant_id=tenant_id,
                call_id=call_id,
                voice=voice,
                characters=spoken_chars,
                engine_tts_inr=cost.tts_inr,
                at=occurred_at,
            )
        )
        if cost.llm_inr is not None:
            rows.append(("llm_tok_out", Decimal(1), cost.llm_inr))
        if minute_cost is not None and minute_cost.own_model is not None:
            rows.extend(
                _own_model_rows(
                    minute_cost.own_model, snapshot.llm_usage, tenant_id=tenant_id, call_id=call_id
                )
            )
        spoken_kchars = sum(
            (qty for unit_type, qty, _ in rows if unit_type == "tts_kchars"), Decimal("0")
        )
        ledger = [(unit_type, qty, unit_cost, meta) for unit_type, qty, unit_cost in rows]
        if snapshot.phone_leg is not None and snapshot.phone_leg.person_s is None:
            unheard = {**json.loads(meta), "kind": _PHONE_UNHEARD_KIND, "unit": "line_min"}
            ledger.append(("other", Decimal(1), None, _json(unheard)))
        for position, used in enumerate(snapshot.backup_usage):
            served = {
                **json.loads(meta),
                "kind": BACKUP_USAGE_META_KIND,
                # With the call and the unit, the row's key (`ux_usage_events_tenant_call_backup`).
                "backup": position,
                "backup_component": used.component,
                "backup_provider": used.provider,
                "backup_model": used.model,
            }
            backup_rows = await _backup_rows(
                session, used, tenant_id=tenant_id, call_id=call_id, at=occurred_at
            )
            ledger.extend(
                ("other", qty, unit_cost, _json({**served, "unit": unit}))
                for unit, qty, unit_cost in backup_rows
            )
            if used.component == "voice" and used.provider == PLAN_BILLED_VOICE:
                # Out of the plan's allotment like a Studio call's, with no Studio minute.
                await bump_cartesia_volume(
                    session,
                    month=ist_billing_month(occurred_at),
                    characters=Decimal(used.characters),
                    call_minutes=Decimal(0),
                )

        for unit_type, qty, unit_cost, row_meta in ledger:
            await session.execute(
                text(
                    "INSERT INTO usage_events (id, tenant_id, call_id, unit_type, qty, "
                    "unit_cost_paid, occurred_at, meta, created_at) VALUES (:id, :tid, :cid, "
                    ":unit, :qty, :cost, :at, CAST(:meta AS jsonb), now())"
                ),
                {
                    "id": uuid7(),
                    "tid": tenant_id,
                    "cid": call_id,
                    "unit": unit_type,
                    "qty": qty,
                    "cost": unit_cost,
                    "at": occurred_at,
                    "meta": row_meta,
                },
            )

        # THE FLEET'S STUDIO VOLUME FOR THE MONTH (D-556). Cartesia bills a monthly
        # subscription with an included allotment, so what a Studio minute COSTS us is a
        # function of how many the whole PLATFORM spoke — a cross-tenant sum, which
        # `usage_events` being FORCE RLS'd makes unaskable in app code (hard rule 1). So the
        # meter that writes the per-tenant rows also moves a platform counter, exactly as
        # the dashboard-AI meter moves `platform_ai_spend` and for the identical reason.
        #
        # IN THIS TRANSACTION, so the counter and the rows it summarises cannot be half
        # written, and EXACTLY ONCE per call because the `already` guard at the top of this
        # function returns before reaching here on a replay. Two INDEPENDENT counts, never
        # one derived from the other: characters off the `tts_kchars` row the BYOK branch
        # wrote, minutes off this call's own billed duration — deriving minutes from
        # characters would put the unmeasured 360-540 speaking band back inside the
        # measurement that exists to replace it.
        if voice == PLAN_BILLED_VOICE_TIER:
            await bump_cartesia_volume(
                session,
                month=ist_billing_month(occurred_at),
                characters=spoken_kchars * CHARS_PER_KCHAR,
                call_minutes=minutes,
            )

        # **THE FLEET'S SPEAKING RATE, THE COST MODEL'S BIGGEST UNMEASURED LEVER (D-557).**
        # Same transaction, same exactly-once guard, same reason as the Studio counter
        # above — and EVERY VOICE, because how fast an agent talks is a fact about the agent
        # and is applied to the Clear floor, which is the Sarvam-voiced one. Two independent
        # totals again: the characters sent to the voice, the same count the synthesis row
        # above used, so a Cartesia invoice and the fleet's chars-per-minute cannot disagree
        # about one call; and the seconds this call actually billed. Deriving either from
        # the other would put the unmeasured 360-540 band back inside the measurement built
        # to replace it.
        #
        # A call with neither an engine count nor a transcript is NOT counted: it would raise
        # the sample size that decides whether the figure may be published while contributing
        # no characters, which is the one way a counter can launder an absence into a low rate.
        if turns > 0 or snapshot.tts_characters is not None:
            await bump_speaking_rate(
                session,
                month=ist_billing_month(occurred_at),
                agent_chars=spoken_chars,
                # A person's half of the call is not time the agent could have spoken in.
                call_seconds=duration_s if transferred is None else transferred.engine_s,
            )

        # WHAT THE CLIENT OWES FOR THIS CALL, which is not what it cost us (P1.1/P1.3).
        #
        # `cost.total_inr` is the ENGINE's charge to US and is never the client's debit: one
        # variable doing both jobs once drained wallets at our cost and booked zero margin.
        #
        # WHICH IST BILLING MONTH THIS CALL BELONGS TO. Resolved here rather than beside
        # the counter write, because the RATES below are a fact about this month and not
        # about today (see the next paragraph). One spelling, `billing.plans
        # .ist_billing_month`, on the instant the ledger rows are stamped with.
        month = ist_billing_month(occurred_at)
        # THE INSTANT THIS MONTH'S TERMS ARE RESOLVED AT, read ONCE and handed to both of
        # them. The plan row below and the self-serve list rate are two terms of the same
        # month, and taking two readings of the clock is how a call that settles across the
        # roll gets its plan from one month and its list price from the other.
        priced_at = month_pricing_instant(month)
        # WHAT A MINUTE COST IN *THIS CALL'S OWN* MONTH (D-492), as a PAIR — one rate per
        # voice — and it is the fallback for a wallet holding no open lot at all.
        #
        # Resolved at the call's own month, never from the live setting: a late-settling
        # call must be priced by the card it was spoken under, and the surcharge beside it is
        # already resolved at `priced_at`. One rate per VOICE, because a single list price
        # would debit a Studio minute on an empty wallet at the Clear rate.
        #
        # `RateCard.list_rates` answers BOTH voices from the card in force in this call's
        # own month — the same table, the same resolution rule and the same ops-console
        # write that `self_serve_rate_at` reads, since `list_rates.record_card` writes the
        # legacy key and the whole card at one instant with the starter pack's Clear rate
        # in both. So the dated-ness D-492 bought is kept and the second voice acquires it.
        fallback_rates = (await rate_card_at(session, at=priced_at)).list_rates()
        # THE PLAN ROW IS READ ONCE HERE and used for both halves below, rather than
        # re-read under the lock: a second reading could land on a different row if an
        # operator changed the plan between the two statements — the wallet debit and the
        # counter would then disagree about the price of one call.
        #
        # **AT THE MONTH'S OWN PRICING INSTANT, NOT AT `now()`, AND THAT IS A MONEY FIX.**
        # `month_pricing_instant` is what `usage_summary` and `billing/charges.py` already
        # resolve a month's terms at — now while the month is open, the month's LAST
        # instant once it is closed — so a statement re-rendered after a price change
        # still quotes the terms that were in force (`billing/plans.py` is the whole
        # argument). This read said `NOW_SQL`, so a call that SETTLES LATE was priced by
        # today's plan while its own month's panel and invoice priced it by that month's:
        # the reconciliation poller's window straddling midnight IST on the 1st, an ARQ
        # retry ladder crossing it, or a vendor that takes minutes to price a call
        # (`engine.py` says so in as many words) all land there. Measured on this tree,
        # one ten-minute call ending on the last day of a month whose ₹2/min terms were
        # superseded by ₹20/min on the 1st (`tests/late_call_prices_at_its_own_month_
        # test.py` is the reproduction):
        #
        #     spend_state.billed_inr   ₹200.00   <- the counter, at today's rate
        #     usage_summary / invoice   ₹20.00   <- that month's own rate
        #
        # The CEILING is deliberately still resolved at `now()` inside the upsert's
        # `caps` CTE (`billing/caps.CAPS_CTE`), and the split is not an inconsistency: a
        # RATE is a term of the month being priced, and a CAP is a question about whether
        # this tenant may dial right now.
        plan_rates = (
            await session.execute(
                text(
                    plan_in_effect_sql(
                        "COALESCE(included_min, 0) AS included_min, "
                        f"overage_rate, {OVERAGE_RATE_SECOND_SQL}, llm_model_surcharge"
                    )
                ),
                {"tid": tenant_id, "at": priced_at},
            )
        ).first()
        # THE PLAN'S TERMS AS THIS CALL SEES THEM. Both rungs, not one: this counter no
        # longer picks a marginal rate per call. It used to — the call's own `tts_tier`
        # chose between `overage_rate` and the second rate, and the allowance was
        # spent in ARRIVAL order — which is a SECOND way of pricing a month beside the one
        # the invoice uses, and the two diverge as soon as a plan quotes both rates.
        # `billing.service.priced_overage` is now the only rule and
        # `_billed_for_this_call` charges the difference this call makes to it.
        included_min = Decimal(str(plan_rates[0])) if plan_rates is not None else Decimal("0")
        overage_rate = (
            Decimal(str(plan_rates[1]))
            if plan_rates is not None and plan_rates[1] is not None
            # A plan that quotes no overage rate accrues nothing, and a list price is
            # deliberately NOT substituted for one (`priced_overage`): the same rate has
            # to price the panel, the cap AND the invoice.
            else Decimal("0")
        )
        # NULL is not zero: "this plan quotes no separate second rate" (bill every
        # overage minute at `overage_rate`) and "the second rung is free" are different
        # plans.
        overage_rate_second = (
            Decimal(str(plan_rates[2]))
            if plan_rates is not None and plan_rates[2] is not None
            else None
        )
        # WHAT THIS CLIENT PAYS FOR CHOOSING A DEARER LANGUAGE MODEL (D-455). NULL is "this
        # plan quotes no model surcharge" and never "the upgrade is free" — the same
        # reading as the second rate above, on the column beside it, and the state every
        # plan is in until a founder decides the number.
        llm_surcharge = (
            Decimal(str(plan_rates[3]))
            if plan_rates is not None and plan_rates[3] is not None
            else None
        )

        # Prepaid credits move with the metering, keyed by call_id so a pipeline
        # re-run cannot double-charge (D-39). Managed tenants are invoiced against a
        # retainer instead, which `charge_for_call` reads from plan_tier.
        #
        # PREPAID HAS NO ALLOWANCE, so the debit needs no month arithmetic and can be
        # taken before the `spend_state` lock: every minute is charged at the list price.
        #
        # AND NOTHING AT ALL IF THIS CALL WAS ON US (D-536; `on_us`, decided at the call's
        # start above). `usage_events` above is untouched — every minute and its real
        # `unit_cost_paid` is still metered, which is the only reason anyone can say what a
        # trial cost us. What does not happen is the wallet debit.
        #
        # AN INBOUND CALL ON AN EMPTY WALLET IS BILLED INTO OVERDRAFT (D-840, founder 20 Oct
        # 2026, replacing the 8 Sep rule that charged it nothing). The call was answered, so
        # its minutes are owed like an outbound call's last minutes; `charge_for_call`
        # records the debit with `allow_negative=True` and the next top-up repays it first
        # (`apply_credit_to_lots`). What bounds the debt is the cutover below, which stops
        # the agents answering once the wallet is empty.
        #
        # THE PREDICATE IS `credits_exhausted`, ASKED AND NEVER RE-DERIVED — the same one
        # the dial gate, the campaign launch gate and the client's own credits screen ask.
        # Read UNDER THE CREDIT LOCK: the lock is re-entrant within the transaction, so
        # `charge_for_call` re-taking it costs nothing, and the order (call lock, then
        # credit, then `spend_state`) is unchanged. Asked only of a wallet motion: a managed
        # client's calls have no credit write to serialize.
        exhausted = False
        if tier in PREPAID_TIERS:
            await lock_tenant_credits(session, tenant_id)
            exhausted = await credits_exhausted(session, tenant_id=tenant_id)
        if exhausted:
            # THE BACKSTOP FOR THE ONE EDGE THE LEDGER CANNOT SEE. The cutover is normally
            # driven by `record_entry`'s crossing of zero, which covers every movement of
            # money. It does not cover an account that becomes exhausted without one — a
            # trial ending over a wallet that was always empty, or a plan tier moving onto
            # the prepaid motion — because `credits_exhausted` reads three facts and only
            # the balance is a ledger entry. This is a call that has just been answered by
            # an agent that should have been silent, so it is also the exact moment we can
            # prove the state is wrong; one enqueue AT MOST ONCE PER CALL (the dedupe key),
            # so a client sitting at zero enqueues one job per inbound call and not one per
            # pipeline retry.
            await enqueue_outbox_once(
                session,
                job=INBOUND_CUTOVER_JOB,
                payload={"tenant_id": str(tenant_id)},
                dedupe_key=f"inbound-cutover:{call_id}",
            )
        # THE UPGRADE THE CLIENT CHOSE (D-455), which is rupees and not minutes: it is a
        # term of this tenant's plan row, not a property of the lots. A prepaid tenant
        # normally has no plan row at all, so this is ₹0.00 and the wallet drains on the
        # minutes alone.
        surcharge_inr = llm_surcharge_billed_inr(
            minutes=client_minutes if llm_bucket != UNSURCHARGED_MODEL else Decimal("0"),
            surcharge=llm_surcharge,
        )
        # WHAT THE WALLET WAS ACTUALLY DEBITED, which under D-547 is no longer computable
        # here: the price of a minute is a property of the LOT that pays for it, and which
        # lots pay is decided by walking them oldest-first inside the debit. So this hands
        # over the DEMAND — minutes, the voice that decides which of each lot's two rates
        # applies, and the list rate as the fallback for a wallet with no lots left — and
        # reads the price back.
        charged_inr = Decimal("0")
        if tier in PREPAID_TIERS and not on_us:
            charged_inr = await charge_for_call(
                session,
                tenant_id=tenant_id,
                call_id=call_id,
                demand=CallDemand(
                    minutes=client_minutes,
                    voice_tier=voice,
                    # THE LIST CARD PRICES ONLY WHAT NO LOT COULD (plan §0 Q5 leaves the
                    # overdraft at the rate of the lot that ran out; this is the case
                    # where there was no lot at all). Resolved at the call's own month,
                    # never at today's, for D-492's reason — and per VOICE, because one
                    # number cannot price two of them (`CallDemand.fallback_rates`).
                    fallback_rates=fallback_rates,
                ),
                extra_inr=surcharge_inr,
            )

        # spend_state is the pre-dispatch gate (TRD §9): caps are enforced BEFORE a
        # call is placed, so this counter has to move with the ledger.
        #
        # The month is the IST billing month, the same one the invoice and the usage
        # panel use (billing `_IST_MONTH`). A UTC month boundary rolls over at 05:30
        # IST, so every call between midnight and 05:30 on the 1st would be counted
        # against the closed month — the counter and the invoice would disagree, and a
        # tenant capped in the old month would stay capped into the new one.
        #
        # THE LOCK IS NOT OPTIONAL AND THE ROW LOCK IS NOT A SUBSTITUTE. This statement
        # reads the tenant's ceiling out of `plans` (through `caps.CAPS_CTE`) and writes
        # `spend_state`. Under READ COMMITTED an updating command sees concurrent effects
        # on the rows it is UPDATING but not on other rows, so without this it blocks on
        # the `spend_state` row, unblocks with the new counters and the OLD ceiling, and
        # overwrites the `capped` a client's own stop button had just armed — their
        # outbound calling resumes mid-runaway-campaign. `billing/caps.py::
        # lock_tenant_spend_state` carries the full argument and the reproduction lives
        # in `tests/money_walk_test.py`. Taken AFTER `charge_for_call`'s `credit:` lock,
        # which is the only order anything takes the two in.
        await lock_tenant_spend_state(session, tenant_id)
        increment = await _counter_increment(
            session,
            tenant_id=tenant_id,
            plan_tier=tier,
            month=month,
            minutes=client_minutes,
            seconds=client_seconds,
            # The rung this call's minutes attribute against — the same value stamped on
            # the row above (one voice quality, so the base rung on every call).
            rung=BASE_OVERAGE_RUNG,
            llm_model_bucket=llm_bucket,
            included_min=included_min,
            rate=overage_rate,
            rate_value=overage_rate_second,
            llm_surcharge=llm_surcharge,
            # WHAT THE PREPAID BRANCH ACCRUES, handed over rather than recomputed (D-547).
            # `spend_state.billed_inr` for a prepaid tenant must equal the sum of the
            # `usage` debits actually taken off their wallet, because the wallet IS their
            # bill (D-39) — and since the debit is now priced by the lots it consumed, the
            # only way to state the same number twice is to state it once.
            prepaid_billed=charged_inr,
            call_id=call_id,
        )
        # A CALL A FREE TRIAL COVERED SPENDS NOTHING OF THE CLIENT'S, ON EITHER MOTION. The
        # rupee ceiling is a limit on what the client pays, so a free minute must not draw
        # it down; pricing it at the list rate here showed a trial client "Spent ₹18" of a
        # trial that cost them nothing and could stop them at a ceiling they never reached.
        # Its minutes count only while the trial runs, as the panel counts them; the period
        # after it counts paid calls only (`month_increment`, D-1023). What the trial gave
        # away is `usage_summary.trial_absorbed_inr`, computed there.
        billed = Decimal("0") if on_us else increment.billed_inr
        counters = (
            await session.execute(
                text(_SPEND_STATE_UPSERT),
                {
                    "tid": tenant_id,
                    "month": month,
                    "minutes": increment.minutes,
                    "spend": cost.total_inr,
                    "billed": billed,
                },
            )
        ).first()
        if counters is not None:
            # The alarm OPERATIONS §4 promised and nothing implemented (R-2): a capped
            # tenant's campaign stops dialling while the console still says "running",
            # and the only trace was a `compliance_blocks` log line. Announced from the
            # write that crosses the line, D-140's shape exactly.
            #
            # Fired INSIDE this transaction, like `ai_quota._announce_platform_headroom`
            # and for the same reason: the alternative is threading a "say this after you
            # commit" through every caller. The cost is bounded and stated — a rollback
            # after this point means one alert about a call that did not meter, which is
            # an operator reading a spend cap that is one call further away than it said.
            minutes_after = Decimal(str(counters[0]))
            billed_after = Decimal(str(counters[1]))
            cap_min = Decimal(str(counters[2])) if counters[2] is not None else None
            cap_spend = Decimal(str(counters[3])) if counters[3] is not None else None
            # DID THIS CALL COUNT? The row's month after the write answers it (see the
            # RETURNING note): anything other than this call's month means the counter is
            # already on a LATER month and `_accumulate` left it alone, so the delta the
            # crossing arithmetic subtracts is zero and no alarm can fire about a call
            # that moved nothing.
            counted = str(counters[4]) == month
            applied_minutes = increment.minutes if counted else Decimal("0")
            applied_billed = billed if counted else Decimal("0")
            if not counted:
                # An operator reading a cap that did not move needs to know a call was
                # deliberately not counted into it. Ids and months only — no rupees, no
                # phone, no lead (hard rules 6 and the log discipline `warn_no_plan_in_
                # effect` states). Not an `alert()`: around a month boundary this is the
                # expected outcome, and an alarm that fires every rollover is a muted one.
                log.info(
                    "spend_counter_skipped_closed_month",
                    extra={
                        "tenant_id": str(tenant_id),
                        "call_id": str(call_id),
                        "call_month": month,
                        "counter_month": str(counters[4]),
                    },
                )
            announce_cap_headroom(
                tenant_id=tenant_id,
                month=month,
                before=cap_fullness(
                    minutes_used=minutes_after - applied_minutes,
                    billed_inr=billed_after - applied_billed,
                    cap_min=cap_min,
                    cap_spend=cap_spend,
                ),
                after=cap_fullness(
                    minutes_used=minutes_after,
                    billed_inr=billed_after,
                    cap_min=cap_min,
                    cap_spend=cap_spend,
                ),
            )
    return len(rows)


#: `meta.kind` of a row adding what a report that came after its call was metered says was used
#: beyond what was recorded then. `unit_type` is `other` with its unit named here, as for a
#: backup: the call's own unit rows are one per call by a unique index.
LATE_REPORT_META_KIND: Final = "late_report"

#: What our cost rows of one call already hold, by who was paid and the unit: the call's own
#: model and voice, each backup, and what earlier late reports added to either.
_RECORDED_USE_SQL: Final = (
    "SELECT CASE WHEN meta->>'kind' = :late THEN meta->>'paid_for' "
    "WHEN meta->>'kind' = :backup THEN concat_ws(':', meta->>'backup_component', "
    "meta->>'backup_provider', meta->>'backup_model') ELSE 'call' END, "
    "CASE WHEN unit_type = 'other' THEN meta->>'unit' ELSE unit_type END, sum(qty) "
    "FROM usage_events WHERE call_id = :cid AND tenant_id = :tid "
    "AND (unit_type <> 'other' OR meta->>'kind' IN (:late, :backup)) GROUP BY 1, 2"
)

#: Tokens in one unit of each of the call's own model rows.
_TOKENS_IN_UNIT: Final[Mapping[str, Decimal]] = {
    "llm_ktok_in": _THOUSAND,
    "llm_ktok_out": _THOUSAND,
    LLM_CACHED_UNIT_TYPE: CACHED_TOKENS_PER_UNIT,
}


#: `meta.paid_for` of phone line minutes nobody had told us of when the call was metered.
_LINE: Final = "phone_line"
_STAMPED_LINE_SQL: Final = (
    "SELECT max(CAST(meta->>'line_minutes' AS numeric)) FROM usage_events "
    "WHERE call_id = :cid AND tenant_id = :tid AND meta->>'kind' IS DISTINCT FROM :late"
)


async def _meter_what_came_late(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    call_id: UUID,
    snapshot: ExecutionSnapshot,
    own_model: str | None,
    voice: VoiceTier,
    minute_cost: MinuteCost | None = None,
) -> int:
    """Our cost for what a call used that nobody had reported when it was metered: a call closed
    without its loop's last word is metered from the last account of it we held, and the report
    may still come (`voice_service.record_report`, `_late_part`).

    Compensating rows of the difference, so running it again finds no difference and writes
    nothing; the caller holds the call's lock. The client's charge, minutes and caps are by the
    call's length, which was known then, and do not move."""
    recorded = {
        (str(who), str(unit)): Decimal(qty)
        for who, unit, qty in (
            await session.execute(
                text(_RECORDED_USE_SQL),
                {
                    "cid": call_id,
                    "tid": tenant_id,
                    "late": LATE_REPORT_META_KIND,
                    "backup": BACKUP_USAGE_META_KIND,
                },
            )
        ).all()
    }
    at = snapshot.ended_at or datetime.now(UTC)
    owed: list[tuple[str, str, Decimal, Decimal | None]] = []

    def owe(who: str, rows: Sequence[tuple[str, Decimal, Decimal | None]]) -> None:
        for unit, qty, price in rows:
            more = qty.quantize(_QTY_Q, rounding=ROUNDING) - recorded.get((who, unit), Decimal(0))
            if more > 0:
                owed.append((who, unit, more, price))

    if own_model is not None:
        rows = _own_model_rows(own_model, snapshot.llm_usage, tenant_id=tenant_id, call_id=call_id)
        before = sum(
            (recorded.get(("call", unit), Decimal(0)) * n for unit, n in _TOKENS_IN_UNIT.items()),
            Decimal(0),
        )
        # An account of fewer tokens than we hold is an older one, not a correction.
        if sum((qty * _TOKENS_IN_UNIT[unit] for unit, qty, _ in rows), Decimal(0)) > before:
            owe("call", rows)
    if snapshot.tts_characters is not None:
        owe(
            "call",
            await _tts_cost_rows(
                session,
                tenant_id=tenant_id,
                call_id=call_id,
                voice=voice,
                characters=snapshot.tts_characters,
                engine_tts_inr=None,
                at=at,
            ),
        )
    for used in snapshot.backup_usage:
        owe(
            f"{used.component}:{used.provider}:{used.model}",
            await _backup_rows(session, used, tenant_id=tenant_id, call_id=call_id, at=at),
        )
    if minute_cost is not None and minute_cost.line_minutes:
        # The line's minutes are in the call's own minute row, so what is held of them is its stamp
        # and what earlier late reports added.
        stamped = await session.scalar(
            text(_STAMPED_LINE_SQL),
            {"cid": call_id, "tid": tenant_id, "late": LATE_REPORT_META_KIND},
        )
        recorded[_LINE, "line_min"] = recorded.get((_LINE, "line_min"), Decimal(0)) + Decimal(
            stamped or 0
        )
        owe(_LINE, [("line_min", minute_cost.line_minutes, minute_cost.line_inr_per_min)])
    for who, unit, qty, price in owed:
        await session.execute(
            text(
                "INSERT INTO usage_events (id, tenant_id, call_id, unit_type, qty, "
                "unit_cost_paid, occurred_at, meta, created_at) VALUES (:id, :tid, :cid, "
                "'other', :qty, :cost, :at, CAST(:meta AS jsonb), now())"
            ),
            {
                "id": uuid7(),
                "tid": tenant_id,
                "cid": call_id,
                "qty": qty,
                "cost": price,
                "at": at,
                "meta": _json(
                    {
                        "kind": LATE_REPORT_META_KIND,
                        "paid_for": who,
                        "unit": unit,
                        "engine": snapshot.engine,
                        "own_model": own_model if who == "call" else None,
                    }
                ),
            },
        )
        spoken = unit == "tts_kchars" or (unit == "kchars" and f":{PLAN_BILLED_VOICE}:" in who)
        if spoken:
            await bump_cartesia_volume(
                session,
                month=ist_billing_month(at),
                characters=qty * CHARS_PER_KCHAR,
                call_minutes=Decimal(0),
            )
    if owed:
        log.info(
            "late_report_metered", extra={"call_id": str(call_id), "units": [o[1] for o in owed]}
        )
    return len(owed)


@dataclass(frozen=True, slots=True)
class _CounterIncrement:
    """What one call moves each `spend_state` counter by. Both come from ONE read.

    `spend_used` is deliberately not here: it is `cost.total_inr`, the engine's charge
    to US, and it needs no month arithmetic at all.
    """

    #: What this call moves `spend_state.minutes_used` by: the counting period's minutes
    #: from the LEDGER (`month_increment`) less what the counter holds, on every tier and
    #: never the call's `duration_s / 60`. Adding it leaves the counter the ceiling is
    #: judged against exactly equal to the "minutes used" the client is shown. Negative
    #: when the counter had drifted above the period's figure.
    minutes: Decimal
    #: What this call adds to `spend_state.billed_inr` — the CLIENT's currency.
    billed_inr: Decimal


async def _counter_increment(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    plan_tier: str | None,
    month: str,
    minutes: Decimal,
    seconds: Decimal,
    rung: str,
    llm_model_bucket: str,
    included_min: Decimal,
    rate: Decimal,
    rate_value: Decimal | None,
    llm_surcharge: Decimal | None,
    prepaid_billed: Decimal,
    call_id: UUID,
) -> _CounterIncrement:
    """This call's contribution to the two `spend_state` counters the cap is judged on.

    **MUST be called with `lock_tenant_spend_state` held**, and AFTER this call's
    `usage_events` rows are written in the same transaction. It reads the month's ledger
    and the caller then writes a figure derived from it, which is the read-then-write
    over money CLAUDE.md's concurrency rule names; the lock is already taken by the only
    caller for the upsert's own sake, so this costs nothing and adds no second lock to
    reason about.

    **THE MINUTE FIGURE IS THE LEDGER'S, ON EVERY TIER**, which is why `month_increment`
    is now called for a prepaid tenant too — the rupee half of its answer is unused
    there, and the read it comes from is the one the minute half needs. What that buys
    is stated in full on `month_increment`: the counter `over_cap_sql` compares against
    is the `minutes_used` `usage_summary` publishes, over the same counting period
    (`counting_window`: from a trial's end, paid calls only), so trial minutes do not
    spend a paid minute ceiling (D-1023). The minute delta is taken against the counter
    as it stands, read under the lock this caller holds, so it SETS the counter to that
    figure and a drifted counter is corrected by the next call.

    PREPAID (`self_serve`, `trial`) RUPEES: `prepaid_billed` verbatim, which is what the
    wallet was actually debited.

    **IT IS PASSED IN, AND UNDER D-547 IT HAS TO BE.** This branch used to recompute the
    debit from `minutes x self_serve_rate` and the argument for doing so was that the two
    are "the same NUMBER but not the same FACT". That argument died with the single rate:
    a call is now priced by walking the wallet's LOTS oldest-first, each frozen at the two
    rates its purchase was sold at, so the price is a property of state that the walk
    itself consumed. Recomputing it here would need a second walk of lots that have
    already moved, and the second answer would be wrong exactly when a call straddled the
    end of a lot — which is the case the whole design exists for. `spend_state.billed_inr`
    for a prepaid tenant must equal the sum of the `usage` debits taken off their wallet
    (the wallet IS their bill, D-39), so it is stated once, by the debit, and carried.

    MANAGED RUPEES: the difference this call makes to the MONTH's overage bill, priced by
    `billing.service.priced_overage` — the same function that prices the client's panel
    and prints the invoice's lines.

    **THIS BRANCH USED TO CARRY ITS OWN PRICING RULE and that was the defect.** It read
    the month's running minutes off `spend_state` and charged
    `over(before + m) - over(before)` at a rate chosen from THIS call's rung, i.e. it
    spent the included allowance in arrival order — where the invoice spends it on the
    DEARER rung first. The two agree for a plan quoting one rate (so they agreed for
    every plan in the database, `plans.overage_rate_second` being an open founder
    decision) and diverge as soon as a second is quoted: measured at ₹880.00 against
    ₹520.00 on a two-rung month whose cheap minutes arrived first, which is a client
    reading two totals for one month on one screen and a spend cap biting against the
    larger. `tests/two_rung_counter_agrees_test.py` is that reproduction.

    Reading the LEDGER rather than the counter also removes the closed-month caveat this
    docstring used to carry: `month_increment` scopes its read to `month`, so a
    call belonging to a closed month prices against that month's own rows rather than
    against whatever the single `spend_state` row happens to be stamped with.
    """
    increment = await month_increment(
        session,
        tenant_id=tenant_id,
        month=month,
        tier=rung,
        llm_model_bucket=llm_model_bucket,
        seconds=seconds,
        included_min=included_min,
        rate=rate,
        rate_value=rate_value,
        llm_surcharge=llm_surcharge,
        call_id=call_id,
    )
    # Zeros for a row stamped with another month: the upsert then rolls a closed row to
    # this month (the delta is the whole figure) or leaves a later one alone.
    held = await read_spend_counters(session, tenant_id=tenant_id, month=month)
    minutes = increment.period_minutes - held.minutes_used
    if plan_tier in PREPAID_TIERS:
        # THE DEBIT ITSELF, to the paisa, surcharge included — see the docstring. The
        # minute figure beside it is still the LEDGER's and not this call's own quotient,
        # which is what keeps the counter the cap is judged against equal to the
        # "minutes used" the client is shown.
        return _CounterIncrement(minutes=minutes, billed_inr=prepaid_billed)
    # MANAGED: the overage this call added, PLUS the model surcharge it added — both
    # differences of the same period read with and without this call, so both telescope to
    # the figures `usage_summary` publishes and the invoice prints.
    return _CounterIncrement(
        minutes=minutes,
        billed_inr=increment.overage_inr + increment.llm_surcharge_inr,
    )


#: How many characters the AGENT spoke on one call, and whether there is a transcript at
#: all — from OUR OWN transcript, in ONE round trip.
#:
#: The same measurement `billing/tts_speaking_rate.py` makes and deliberately the same
#: SQL shape: `COALESCE(text_redacted, text)` reads the default-redacted column first, and
#: the aggregate returns a LENGTH and never a character, so hard rules 5 and 6 are not
#: engaged. It runs AFTER `_persist_transcript`, which is what puts the rows there.
#:
#: **THE TURN COUNT IS THE SECOND FIGURE AND IT IS NOT DECORATION** (D-557): a zero
#: character count means "the agent said nothing" on a call that HAS a transcript and
#: "we have no transcript" on one that does not, and the fleet speaking-rate counter must
#: include the first and exclude the second — exactly the population `tts_speaking_rate
#: ._AGENT_CHARS_PER_CALL` samples with its JOIN. `FILTER` rather than a second query,
#: because the answer to both questions is one scan of one call's turns.
_AGENT_CHARS_ON_CALL: Final = (
    "SELECT count(*), COALESCE(SUM(length(COALESCE(text_redacted, text))) "
    "FILTER (WHERE speaker = 'agent'), 0) FROM transcript_turns "
    "WHERE tenant_id = :tid AND call_id = :cid"
)


async def _agent_transcript(
    session: AsyncSession, *, tenant_id: UUID, call_id: UUID
) -> tuple[int, int]:
    """`(turns, agent_chars)` for one call. Read ONCE per call and used twice.

    It used to be read inside `_tts_cost_rows`, on the Cartesia branch only. Both the
    synthesizer cost row and the fleet speaking-rate counter need the same count, and
    fetching it twice would be the redundant round trip CLAUDE.md's coverage-ratchet note
    names as the usual cause of a branch nobody can reach.
    """
    row = (
        await session.execute(text(_AGENT_CHARS_ON_CALL), {"tid": tenant_id, "cid": call_id})
    ).one()
    return int(row[0]), int(row[1])


#: `usage_events.meta` key: which count of synthesised characters the call was metered on.
TTS_CHARACTERS_SOURCE_META_KEY: Final = "tts_characters_source"
TtsCharactersSource = Literal["engine", "transcript"]


def spoken_characters(
    engine_count: int | None, transcript_chars: int
) -> tuple[int, TtsCharactersSource]:
    """The characters this call sent to the voice, and which count that is.

    The engine's own count when it gave one (D-796): every reply, the greeting, fillers and
    text the caller cut off, which is what a voice provider bills. The agent's transcript misses all
    but the replies, so it is the fallback for a call the engine did not count (calls before 15 Oct
    2026, or an engine with no count). A null engine count is read as unknown, not as zero."""
    if engine_count is not None:
        return engine_count, "engine"
    return transcript_chars, "transcript"


#: Characters per unit of `usage_events.qty` on a `tts_kchars` row. See
#: `billing/models.CLIENT_BILLED_UNIT_TYPES` for why the unit is a THOUSAND and not one.
_CHARS_PER_KCHAR: Final = Decimal("1000")


async def _tts_cost_rows(
    session: AsyncSession,
    *,
    tenant_id: UUID,
    call_id: UUID,
    voice: VoiceTier,
    characters: int,
    engine_tts_inr: Decimal | None,
    at: datetime,
) -> list[tuple[str, Decimal, Decimal | None]]:
    """The `usage_events` rows for this call's SYNTHESIZER leg — none, one, or two.

    ⚠ **`voice` IS A RUNG AND THIS FUNCTION COMPARED IT AGAINST A VENDOR'S NAME UNTIL
    19 SEP 2026.** The test was `if voice != "cartesia"`, which resolved correctly only
    while the premium rung and its vendor shared a word. D-630 renamed the rungs
    `clear`/`studio`, and the comparison silently became unsatisfiable: EVERY call took the
    non-BYOK arm, so a Studio call wrote no `tts_kchars` row and its synthesis cost
    vanished from the ledger entirely — a gap on the exact leg this function exists to
    meter. The parameter is typed `VoiceTier` now, so the next rename is a type error.

    Two rungs, two sources of truth, and which one applies is a property of the rung:

    * **Clear** — the engine buys the synthesis and reports what it charged. That figure
      is the cost, on a `tts_chars` row at `qty = 1`, exactly as before. (Whether the
      engine's own figure is right is OPERATIONS §2 gate 7 and is not this seam.)
    * **Studio** — BYOK, so the engine is *expected* to charge nothing. The cost is the
      operator-attested plan rate times the characters sent to the voice
      (`spoken_characters`), on a `tts_kchars` row whose `qty` is that count in
      thousands — PLUS, if the engine reported a charge anyway, that charge on a
      `tts_chars` row beside it, with an alarm. Hence a LIST: on that one path this call's
      synthesis has two costs from two vendors, and dropping either is dropping money.

    **AND IT WRITES NO ROW AT ALL RATHER THAN A ZERO, when a Cartesia call has no attested
    price.** A `unit_cost_paid` of ₹0 on a leg that really cost money is a FABRICATED ZERO
    on an append-only ledger — the defect `billing/rates.py` argues at length is worse
    than a gap, because the gap is visible and the zero is not. It is also a state that
    should be unreachable: `agents/voice_offer.offerable_voices` refuses a Cartesia voice
    while no price is attested, so reaching here means a price was WITHDRAWN under a live
    agent, which is an operator error somebody has to be told about rather than a number
    to invent. The alert is the telling.
    """
    if voice != PLAN_BILLED_VOICE_TIER:
        return [] if engine_tts_inr is None else [("tts_chars", Decimal(1), engine_tts_inr)]
    rows: list[tuple[str, Decimal, Decimal | None]] = []
    if engine_tts_inr is not None and engine_tts_inr > 0:
        # WHETHER BOLNA BILLS THE BYOK LEG IS OPERATIONS §2 GATE 51, AND THIS IS THE ONLY
        # MEASUREMENT OF IT WE WILL EVER GET. Their pricing page says a component you bring
        # your own key for is not charged, and this branch used to act on that reading by
        # ignoring `engine_tts_inr` on a Cartesia call entirely — so if the reading is
        # wrong, a real vendor charge vanished with no row, no alarm, and the gate's one
        # observation thrown away on every call. Recorded BESIDE ours rather than instead
        # of it: our `tts_kchars` row is the plan cost we actually pay Cartesia, this is
        # what the engine additionally charged, and the two are different money. The alarm
        # is what makes it a measurement rather than a line nobody reads.
        alert(
            "WORKER_TERMINAL",
            "engine_billed_byok_tts",
            detail=(
                "the engine reported a non-zero synthesizer charge on a Cartesia (BYOK) "
                "call, which its pricing page says should be free. The charge HAS been "
                "metered beside our own plan cost, so no money is missing from the ledger "
                "— what is in doubt is OPERATIONS §2 gate 51: if the engine really bills "
                "this leg, every Cartesia call is costing more than the margin model says. "
                "Check the engine invoice against these rows and settle the gate."
            ),
            call_id=str(call_id),
            tenant_id=str(tenant_id),
        )
        rows.append(("tts_chars", Decimal(1), engine_tts_inr))
    price = (await attested_tts_prices(session, at=at)).get("cartesia")
    if price is None:
        alert(
            "WORKER_TERMINAL",
            "cartesia_call_without_attested_tts_price",
            detail=(
                "a call ran on the Cartesia voice while no TTS price is attested for it, "
                "so its synthesizer cost could not be metered and NO cost row was written "
                "for that leg. The margin on this call reads better than it is. Attest the "
                "plan's rate in the ops model-pricing panel; the voice should not have been "
                "offerable without one."
            ),
            call_id=str(call_id),
            tenant_id=str(tenant_id),
        )
        return rows
    # `characters` is the caller's (`spoken_characters`), shared with the fleet speaking-rate
    # counter — the same characters, so a Cartesia invoice and the fleet's chars-per-minute
    # can never disagree about one call.
    spoken = Decimal(characters)
    # A call whose agent spoke nothing synthesised nothing. `qty = 0` with a real price is
    # the honest row — `_ROW_COST_SQL` reads a zero-qty row as a whole-leg row (D-370), so
    # writing NO row is what keeps it out of the cost side rather than putting the rate on
    # it as a leg total.
    if spoken <= 0:
        return rows
    rows.append(("tts_kchars", spoken / _CHARS_PER_KCHAR, price.inr_per_1k_chars))
    return rows


def reads_hot(
    business_outcome: BusinessOutcome | None, *, connected: bool, goal_reached: str | None = None
) -> bool:
    """Does this call make its lead hot? Only through the agent's own outcome for it (D-836):
    an outcome the owner, or the AI draft, said moves a lead to Hot, on a call that
    connected and whose campaign goal, if one was judged, was met — the same condition
    `after_call_status` raises the lead to `hot` on."""
    return (
        connected
        and business_outcome is not None
        and business_outcome.lead_status == "hot"
        and goal_reached not in _GOAL_NOT_SHOWN
    )


async def _maybe_notify_hot_lead(
    tenant_id: UUID,
    agent_id: UUID,
    lead_id: UUID | None,
    call_id: UUID,
    business_outcome: BusinessOutcome | None,
    *,
    connected: bool,
    data: dict[str, Any],
    labels: dict[str, str],
) -> str:
    """Tell everyone who hears about hot leads about this call (FLOWS §6), when it made its
    lead hot or the call's campaign's or line's rule matched (`team_alerts.queue_after_call`).

    A hot call moves the lead through `_advance_lead_status`, so the move is recorded on the
    lead's timeline and reaches a CRM as `lead.updated`; after `_upsert_lead` has already
    moved it that call is a no-op. The alert is queued whether or not the status moved: a
    person may have set the lead's status, and a second hot call from a lead already hot is
    still news. Each person is queued once per call, so a replay queues nothing.

    Returns `not_worth_telling`, `queued` or `already_told` for the stage span: an owner
    asking "why did I not get the alert" needs the first told apart from the last.
    """
    async with tenant_session(tenant_id) as session:
        goal_reached = (
            await session.execute(
                text("SELECT goal_reached FROM calls WHERE id = :cid AND tenant_id = :tid"),
                {"cid": call_id, "tid": tenant_id},
            )
        ).scalar()
        hot = reads_hot(business_outcome, connected=connected, goal_reached=goal_reached)
        if hot and lead_id is not None:
            await _advance_lead_status(session, lead_id, "hot", call_id=call_id)
        return await team_alerts.queue_after_call(
            session,
            tenant_id=tenant_id,
            agent_id=agent_id,
            call_id=call_id,
            lead_id=lead_id,
            hot=hot,
            outcome_key=business_outcome.key if business_outcome else None,
            outcome_label=business_outcome.label if business_outcome else None,
            data=data,
            labels=labels,
        )


# --- job 3: reconciliation ----------------------------------------------------

# How long after hangup the post-call pipeline is DEFINITELY late rather than merely
# in flight. Two readers, one number, on purpose:
#
# - `_pipeline_settled` will not re-drive a call younger than this, so the poller never
#   races a pipeline that is still working;
# - `dispatcher.report_stalled_pipeline` alerts past it.
#
# So "the alarm says this call was dropped" and "the poller will try to repair it" are
# the same instant by construction rather than two numbers that agree today. The value
# has to clear the pipeline's whole retry ladder (`RETRY_BACKOFF_S` = 30s + 120s, plus
# three job runs) with room to spare; ten minutes is roughly four times it, and is well
# inside the poller's own 30-minute listing window so a stalled call still gets ticks.
PIPELINE_STALL_AFTER = timedelta(minutes=10)


# THE ONE RULE for "this call was owed an extraction", as SQL, because two readers need
# it and neither can see the other's inputs.
#
# `_post_call_stages` decides in Python — `needs_extraction = bool(spec.fields or
# transcript_text)` — and both of its inputs are durable afterwards: the turns are rows
# and the schema is a row. So the same question is answerable from the database alone,
# which is what `dispatcher.report_stalled_pipeline` (no snapshot, no engine) and
# `_pipeline_settled` (a snapshot, but the schema is still only in the database) both
# need. Written once here rather than twice in two SQL strings, in the same style as
# `billing.caps.over_cap_sql`: the caller supplies the joins, this supplies the rule.
#
# CONTRACT: the caller must alias `calls` as `c`; the rule needs no join, so a call whose
# agent row was since removed still counts on its transcript alone.
#
# WHY IT MATTERS THAT IT IS THE SAME RULE: without it the stall alarm counted every
# completed call with no `call_extractions` row, and a silent call on an agent with no
# schema fields legitimately has none — `needs_extraction` is false for it and the
# pipeline writes nothing. Those calls are permanently inside the 24-hour window, so the
# alarm fired on healthy traffic twice an hour forever, which is how an alarm stops
# being read before the first real stall arrives.
EXTRACTION_OWED_SQL = (
    "(EXISTS (SELECT 1 FROM transcript_turns t WHERE t.call_id = c.id) "
    # The call's job's list (D-1028), as `_load_call_context` picks it.
    "OR EXISTS (SELECT 1 FROM campaigns g WHERE g.id = c.campaign_id "
    "AND jsonb_array_length(g.extraction_fields) > 0) "
    "OR EXISTS (SELECT 1 FROM campaigns g WHERE c.campaign_id IS NULL "
    "AND c.id = ANY (g.test_call_ids) AND jsonb_array_length(g.extraction_fields) > 0) "
    "OR EXISTS (SELECT 1 FROM inbound_lines l WHERE l.id = c.inbound_line_id "
    "AND jsonb_array_length(l.extraction_fields) > 0))"
)


def _expected_artifacts(
    snapshot: ExecutionSnapshot, *, extraction_owed: bool, crm_fanout_owed: bool
) -> tuple[str, ...]:
    """What a FINISHED pipeline must have left behind for THIS execution.

    The whole trick of the probe below, and the reason it needs no schema column. Asked
    without the snapshot, "is there a usage row" is unanswerable — a cost-less call, a
    silent call and a call with no number to key a lead on are all legitimately bare, so
    every absence reads as a stall and every healthy call is re-driven forever. Asked
    WITH the snapshot in hand, the ambiguity is gone: the engine's own record says
    whether this execution had a cost and whether it had a transcript, and an artefact
    the engine's data implies is one the pipeline owed.

    Four artefacts, each gated on the condition the pipeline itself gates on:

    - `transcript_turns` — `_persist_transcript` upserts one row per turn and returns
      early only on an empty transcript.
    - `usage` — `_meter` writes rows for every call whose snapshot carries a cost, and
      returns early only when rows already exist. Cost present with no usage row is a
      pipeline that did not reach step 5.
    - `extraction` — owed exactly when `needs_extraction` would be true, which the
      caller resolves with `EXTRACTION_OWED_SQL` because half of it lives in the
      database rather than in the snapshot.
    - `crm_fanout` — the D-23 outbound sync, step 8 and therefore LAST. See below.

    **THE FOURTH ONE CLOSES THE HOLE THAT MADE THIS LIST A GUARANTEE OF THE FIRST FIVE
    STEPS RATHER THAN OF THE PIPELINE** (P6.4). `_post_call_stages` has eight steps and
    this list covered three, all of them at or before step 5. Steps 6, 7 and 8 — the
    hot-lead notification, the campaign-contact resolution and the CRM fan-out — run
    AFTER metering, each in its own transaction. So a pipeline that died between step 5's
    commit and step 8 left `usage_events` written, this probe answered `settled`, and the
    poller never came back: **the client's CRM was never told about that call, and nothing
    anywhere recorded that it was not told.** `report_stalled_pipeline` could not see it
    either — `EXTRACTION_OWED_SQL` asks only about extraction.

    The justification this docstring used to carry ("a pipeline that reached metering
    reached the lead upsert") is true, and true of step 4, which PRECEDES metering. It
    proves nothing about 6-8, and the two sentences had been read as one.

    **WHY THE CRM FAN-OUT AND NOT ALL THREE.** It is the last step, so its presence
    implies 6 and 7 ran; and it is the only one of the three with a durable artefact that
    is not conditional on something this function cannot see. Step 6's notification is
    skipped for a lead that is not hot, and step 7's is a no-op for a call that was not a
    campaign dial — both legitimately leave nothing, which is exactly the ambiguity that
    makes an artefact useless as a probe.

    **AND WHY IT NEEDS `has_crm_endpoint`.** `integrations.enqueue_events` writes one
    outbox row per SUBSCRIBED ACTIVE ENDPOINT and returns 0 when there are none — which
    is most tenants, most of the time. Expecting the artefact unconditionally would make
    every call on every tenant without a CRM integration read as `unfinished_pipeline`
    forever, re-driving a whole pipeline (including a billed extraction) on every tick.
    That is precisely the failure this function's first paragraph exists to prevent, one
    artefact later.

    NOT a lead: `_upsert_lead` returns None when the other party has no number, and that
    is invisible from here without re-deriving the direction rule. Its absence is
    covered transitively — a pipeline that reached metering reached the lead upsert.

    **THE SNAPSHOT MUST BE A COMPLETE ONE, AND THIS FUNCTION CANNOT CHECK THAT** (D-187).
    Everything above turns an ABSENCE in the engine's record into "nothing was owed",
    which is sound for `get_execution` and unproven for a `list_executions` row — the
    contract calls those summaries. `_pipeline_settled` is where that gap is closed: it
    confirms an empty expectation set against the authenticated read before believing it.
    """
    expected: list[str] = []
    if snapshot.transcript:
        expected.append("transcript")
    if _owes_usage(snapshot):
        expected.append("usage")
    if extraction_owed:
        expected.append("extraction")
    # Step 8 gates on exactly this status, so this list does too — a call that did not
    # complete was never owed a fan-out.
    if snapshot.status == "completed" and crm_fanout_owed:
        expected.append("crm_fanout")
    return tuple(expected)


#: What the poller decided about one execution. `settled` is the only answer that means
#: "do nothing"; the other two are repair kinds, and they are separate because they are
#: different incidents — `missing_call` is a webhook we never received (the engine
#: retries on a non-2xx or a timeout but publishes no bound on that retry, so a delivery
#: can still be lost for good — see `reconcile_executions`) and `unfinished_pipeline` is a
#: webhook we DID receive
#: and then dropped on our own side. One counter for both would have made the second
#: invisible for as long as the first kept happening.
ReconcileVerdict = Literal["settled", "missing_call", "unfinished_pipeline"]


async def _pipeline_settled(engine_name: str, snapshot: ExecutionSnapshot) -> ReconcileVerdict:
    """Is there nothing left for the post-call pipeline to do for this execution?

    THE QUESTION CAN ONLY BE ASKED INSIDE THE OWNING TENANT'S SESSION. `calls` is
    FORCE-RLS'd, so the untenanted probe this replaced returned zero rows for every
    execution ever placed — the poller therefore re-drove its entire 30-minute window on
    every tick and counted every healthy call as a repair, which both hides the real
    repairs the metric exists to surface and re-runs the pipeline for calls that were
    never broken.

    The route table is the same bridge `ingest_engine_event` uses, and it is deliberately
    not tenant-scoped precisely so this resolution needs no RLS exemption (hard rule 1).
    An execution we cannot map is handed to ingest anyway: it alerts on the unmapped
    agent, which is the outcome we want for a mis-provisioned agent.

    **IT USED TO ASK "IS THE CALL ROW WRITTEN", WHICH IS A DIFFERENT QUESTION, AND THE
    DIFFERENCE WAS A CALL LOST FOREVER.** `ingest_engine_event` writes `status =
    'completed'` and only THEN enqueues the pipeline, so a pipeline that never ran —
    Redis refused the enqueue, the worker was killed mid-job, the retry ladder ran out —
    left a completed call row with no transcript, no extraction, no lead and no usage
    event, and the probe skipped it on every subsequent tick. D-31 calls the poller the
    guarantee of record; for that shape it guaranteed only the status line. Measured
    rather than argued: ten consecutive ticks repaired nothing and the artefacts stayed
    at zero (`tests/poller_guarantee_test.py` is that experiment, kept).

    Widening it was previously rejected on the grounds that there is no honest marker,
    and that rejection was right about the marker and wrong about the question: see
    `_expected_artifacts`, which reads the ambiguity out by asking what THIS snapshot
    implies instead of what calls in general have. The alternative — a
    `calls.pipeline_completed_at` column set in the last stage's transaction — would
    answer "did the pipeline run", which is strictly weaker than "did the pipeline leave
    what it owed": a run that completed while silently producing nothing is exactly the
    shape a stage marker reports as healthy.

    THE GRACE IS PART OF THE PROBE, not a caller's concern. Inside
    `PIPELINE_STALL_AFTER` a bare completed call is overwhelmingly a pipeline that is
    queued or walking its retry ladder, and re-driving it would put a second extraction
    (a model round trip, billed) alongside one that is about to finish. Past it, the
    pipeline is late by the SLO's own definition and the poller is what repairs it.

    A CALL THAT REACHED NOBODY (`busy`, `no_answer`, `voicemail`, `failed`) owes no
    conversation, so it is asked the two things its pipeline always leaves: the outcome on
    its row, and its campaign contact off `dialing`. Read as "no completed call row", every
    unanswered dial was re-driven whole on each tick of the listing window and counted as a
    lost webhook.

    Costs one extra statement per completed execution and no extra round trip: every
    EXISTS probe rides the same SELECT as the call row.
    """
    resolved = await _route_of_call(engine_name, snapshot.engine_agent_ref, snapshot)
    if resolved is None:
        return "missing_call"
    tenant_id, _agent_id = resolved
    async with tenant_session(tenant_id) as session:
        row = (
            await session.execute(
                text(
                    "SELECT c.ended_at, "
                    "  EXISTS (SELECT 1 FROM transcript_turns t WHERE t.call_id = c.id) "
                    "    AS has_transcript, "
                    "  EXISTS (SELECT 1 FROM usage_events u WHERE u.call_id = c.id) AS has_usage, "
                    "  EXISTS (SELECT 1 FROM call_extractions e WHERE e.call_id = c.id) "
                    "    AS has_extraction, "
                    # STEP 8's artefact (P6.4), read off the call row the query already
                    # has. It used to be a correlated EXISTS containment-scanning the
                    # whole outbox — per completed execution, per tick, over a table with
                    # no index on `job` and nothing that prunes it (P6.7). One writer
                    # (`_mark_crm_notified`, in the same transaction as the fan-out) and
                    # one reader, so the probe and the writer cannot spell the question
                    # two ways, which was the earlier concern and is now structural
                    # rather than a matched pair of literals.
                    #
                    # It also stops depending on the outbox being immortal — which the
                    # prune sweep this release adds would have quietly broken, turning
                    # every call older than the floor into a permanent "unfinished
                    # pipeline" the poller re-drove forever.
                    "  (c.crm_notified_at IS NOT NULL) AS has_crm_fanout, "
                    # And whether one was OWED at all, because a tenant with no
                    # subscribed active endpoint gets zero outbox rows from a perfectly
                    # healthy pipeline — and expecting the artefact anyway would re-drive
                    # every call on every tick forever.
                    #
                    # IMPORTED, NOT MIRRORED. This used to restate the predicate and the
                    # restatement dropped the `kind = ANY(...)` half, so a third endpoint
                    # kind landing in the CHECK constraint ahead of its worker would have
                    # turned every completed call for that tenant into a permanent
                    # `unfinished_pipeline` — re-driven hourly, with a billed extraction
                    # each time. `subscribed_endpoint_sql` carries the argument.
                    #
                    # BARE NAME, not `integrations.subscribed_endpoint_sql`, and that is a
                    # requirement rather than a style: `scripts/check_raw_sql.py` resolves
                    # a helper's return value only through a plain-name call, because
                    # `module.helper(...)` and `obj.helper(...)` are indistinguishable in
                    # the AST — resolving attribute calls would let any object with a
                    # same-named method inherit this function's safety verdict. Written
                    # the other way, this line fails the injection guard.
                    "  EXISTS (SELECT 1 FROM outbound_webhooks w WHERE "
                    f"    {subscribed_endpoint_sql('w')}) AND c.forwarding_test_id IS NULL "
                    "    AS crm_fanout_owed, "
                    f"  {EXTRACTION_OWED_SQL} AS extraction_owed, "
                    "  c.status, (c.outcome_tag IS NOT NULL AND NOT EXISTS ("
                    "    SELECT 1 FROM campaign_contacts cc WHERE cc.last_call_id = c.id "
                    "    AND cc.status = 'dialing')) AS unreached_settled "
                    "FROM calls c "
                    "WHERE c.engine_call_id = :ecid AND c.tenant_id = :tid "
                    "AND c.status = ANY(:terminal) LIMIT 1"
                ),
                {
                    "ecid": snapshot.engine_call_id,
                    "tid": tenant_id,
                    # The predicate's own binds, so the probe and `enqueue_event` cannot
                    # even be given different kinds.
                    "event": "call.completed",
                    "kinds": list(integrations.DELIVERABLE_KINDS),
                    "terminal": sorted(TERMINAL_STATUSES),
                },
            )
        ).first()
    if row is None or (snapshot.status == "completed" and row[7] != "completed"):
        # No ended call row at all, or one that does not know it was answered: the original
        # question, and still the common case — a webhook that never arrived.
        return "missing_call"
    (
        ended_at,
        has_transcript,
        has_usage,
        has_extraction,
        has_crm_fanout,
        crm_fanout_owed,
        extraction_owed,
        status,
        unreached_settled,
    ) = row
    present = {
        "transcript": bool(has_transcript),
        "usage": bool(has_usage),
        "extraction": bool(has_extraction),
        "crm_fanout": bool(has_crm_fanout),
    }
    # `ended_at` is the engine's instant, not ours, and it can be absent on a call the
    # engine completed without one. Fall back to the snapshot's own value and, failing
    # that, treat the call as too young to judge: guessing "late" from a missing
    # timestamp would re-drive on every tick, which is the loop this probe exists to
    # avoid.
    finished_at = ended_at or snapshot.ended_at
    late = finished_at is not None and datetime.now(UTC) - finished_at >= PIPELINE_STALL_AFTER
    if status != "completed":
        return "unfinished_pipeline" if late and not unreached_settled else "settled"

    expected = _expected_artifacts(
        snapshot, extraction_owed=bool(extraction_owed), crm_fanout_owed=bool(crm_fanout_owed)
    )
    # A listing row carries no turns, so an answered call that settled without its
    # transcript reads as settled from it; the fetch says whether the engine now holds
    # one (D-848). Bounded like the confirm read below: only late, only for a call with
    # talk time and no stored turn.
    unconfirmed_silence = late and not present["transcript"] and awaiting_transcript(snapshot)
    if unconfirmed_silence or (not expected and late and not any(present.values())):
        # THE SNAPSHOT THE POLLER HOLDS IS A LISTING ROW, AND A LISTING ROW IS A SUMMARY
        # (D-187). `_expected_artifacts` reads what a call was owed off the engine's own
        # record, which is only sound while that record is COMPLETE.
        # `reconcile_executions` — this function's one production caller — passes rows
        # from `list_executions`, and nothing promises those carry the cost and the
        # transcript `get_execution` does: the contract calls them summaries
        # (`VoiceEngine.get_execution`). For Bolna the spec now says they ARE the same
        # shape — `GET /v2/agent/{id}/executions` returns `data[]` of `AgentExecution`,
        # the very schema `GET /executions/{id}` returns (VERIFIED-OAS, D-350) — which
        # makes this belt-and-braces for that engine rather than load-bearing. It stays,
        # for two reasons: a schema is what the vendor SAYS the server returns and no
        # captured payload has confirmed it (OPERATIONS §2 gate 6), and this function is
        # engine-agnostic — Cartesia's listing genuinely is a summary. Both adapters
        # happen to build listing rows with the same code as fetches, and the Bolna stub
        # returns whole execution documents, so the conformance suite cannot fail on the
        # assumption either — which is exactly why it survived as a silent premise.
        #
        # If it is wrong the failure is silent and total for one population: a completed
        # call whose pipeline died, on an agent with no extraction schema and a tenant
        # with no CRM endpoint, implies NOTHING from a summary row — `settled`, forever,
        # never transcribed, never metered, never invoiced, and no alert anywhere. That
        # is the shape D-31 appoints this poller to recover.
        #
        # So an EMPTY expectation set is confirmed against the authenticated read before
        # it is believed, and only there — the three conditions bound the cost tightly.
        # `not expected`: the row carried neither cost nor transcript, so a healthy call
        # under a rich listing never reaches this line. `not any(present.values())`: the
        # database holds nothing either, so a call whose pipeline ran is answered from
        # its own artefacts with no vendor request at all. `late`: the 10-minute grace
        # has elapsed, and the 30-minute listing window then admits the execution about
        # three more times, so a genuinely silent call costs a handful of reads in its
        # whole life rather than one per tick.
        #
        # A failing read PROPAGATES: `reconcile_executions` counts it as `unreached` and
        # says so in `reconciliation_probe_incomplete`, which already reports repairs as
        # a floor. Swallowing it would answer `settled` on no evidence, which is the
        # defect this block exists to remove.
        snapshot = await get_engine().get_execution(snapshot.engine_call_id)
        expected = _expected_artifacts(
            snapshot, extraction_owed=bool(extraction_owed), crm_fanout_owed=bool(crm_fanout_owed)
        )

    missing = [name for name in expected if not present[name]]
    if not missing or not late:
        return "settled"
    log.warning(
        # Ids and artefact NAMES only (hard rule 6) — `missing` is a fixed vocabulary
        # from `_expected_artifacts`, never anything read out of a payload.
        "reconciliation_pipeline_unfinished",
        extra={"execution_id": snapshot.engine_call_id, "missing": ",".join(missing)},
    )
    return "unfinished_pipeline"


async def callable_tenants() -> list[UUID]:
    """Every tenant that can have call rows at all.

    `engine_agent_routes` is the SAME non-tenant-scoped bridge `ingest_engine_event`
    uses, and it exists precisely so a cross-tenant resolution needs no RLS exemption
    (hard rule 1, `db/registry.py`). A call row is only ever created for an agent the
    engine knows, the publish path upserts the route in the transaction that mints the
    ref, and routes are deactivated rather than deleted — so this set covers every
    tenant a stalled call can belong to, without walking organizations that have never
    taken one.

    Deliberately unfiltered on `active`: an agent unpublished after a call still leaves
    that call's extraction owed.

    IT LIVES HERE RATHER THAN IN `dispatcher.py`, WHERE IT WAS WRITTEN. Two sweeps now
    need it — `report_stalled_pipeline` and this module's `_reconcile_outstanding_calls`
    (D-242) — and `dispatcher` already imports `pipeline`, so a second copy was the only
    other way and would have been a second answer to "which tenants can hold a call".
    """
    async with untenanted_session() as session:
        rows = (
            (
                await session.execute(
                    # ORDER BY for `retention._due_tenants`' reason: without it the order
                    # is planner-dependent, so which tenants a partially failing sweep
                    # reached changed from tick to tick.
                    text("SELECT DISTINCT tenant_id FROM engine_agent_routes ORDER BY tenant_id")
                )
            )
            .scalars()
            .all()
        )
    return [UUID(str(row)) for row in rows]


# --- the half of the guarantee the LISTING cannot cover (D-242) ---------------
#
# `list_executions` asks the vendor for executions whose `created_at` is at or after
# `now - 30 minutes` — a filter on when the execution was CREATED (Bolna spells the
# parameter `from`; D-353 corrected the adapter, which until then sent a `created_after`
# that does not exist to an endpoint that does not exist). The poller's promise is about
# when a call FINISHED, and those are the same instant only for calls shorter than the
# window. For a call that ran 40 minutes, `completed` lands ~43 minutes after creation and
# every listing from then on excludes it: the execution falls out of the window before its
# terminal transition ever happens. Bolna's webhook is unsigned and lossy — the hosted
# platform retries on non-2xx (D-352), but a receiver that was DOWN gets no delivery at
# all — so ONE lost delivery on a long call left it never transcribed, never
# metered, never invoiced — and invisible to everything else: `report_stalled_pipeline`
# asks `EXTRACTION_OWED_SQL`, which only sees calls already recorded `completed`, and the
# row a lost terminal webhook leaves behind is stuck at `in_progress`.
#
# Nothing in this tree ever said the poller's coverage was bounded by call DURATION. That
# is the silent premise D-31/D-32 exist to forbid, sitting under the one mechanism
# appointed the guarantee of record.
#
# WHY NOT JUST WIDEN THE LISTING WINDOW. A `created_after` of 25 hours would cover the
# tail, and it would also re-list a whole day of executions on every sweep — past
# `_LISTING_MAX_PAGES` for any real fleet, so the poller would report
# `reconciliation_listing_incomplete` on every healthy tick and train the operator to
# ignore the one alarm that says calls are unrecoverable. It also does nothing at all for
# a call that never completes.
#
# WHY NOT AN `updated_after` FILTER. Because the vendor has none. Its executions listing
# publishes exactly two time filters, `from` and `to`, and both are documented against
# `created_at` (VERIFIED-OAS, `bolna-ai/skills@28b24aa references/openapi.yml`). This used
# to say the parameter would be a GUESS because "Bolna publishes no OpenAPI spec"; they
# publish one, it has been read, and the answer it gives is that no freshness filter
# exists. So this job is not a stopgap awaiting a gate — it is the only mechanism that
# covers a call longer than the window, permanently.
#
# WHAT THIS DOES INSTEAD is ask the engine about the executions WE ALREADY KNOW ARE
# OUTSTANDING. A call row exists from its first transition (`_ingest_stages` upserts on
# every one), so our own `calls` table already names every call whose ending we never
# heard about — see `_OUTSTANDING_CALLS_SQL` for the two shapes that takes. Each candidate
# gets one authenticated `get_execution` — the read D-187 made `_pipeline_settled` trust —
# and anything the pipeline still owes is re-driven through the same `INGEST_JOB` under the
# same fixed job id, so this job and the listing sweep cannot queue one call's repair
# twice.
#
# ITS OWN CRON RATHER THAN A SECOND PHASE OF `reconcile_executions`, and the reason is
# cost shape. This sweep is O(tenants) — `calls` is FORCE-RLS'd, so "which tenants hold an
# unfinished call" can only be asked one tenant session at a time, exactly as
# `report_stalled_pipeline` asks its question. Bolting that onto the 10-minute guarantee
# tick would triple the fleet-wide fan-out to buy a recovery latency nobody needs: the
# COMMON path (a short call whose webhook was lost) is already covered by the listing
# within ten minutes, and the population this job exists for is calls that have already
# been unfinished for longer than the stall window. Half-hourly, offset from both
# neighbours so the three fan-outs do not collide.

#: How long a non-terminal call row is left alone before the engine is asked about it
#: directly. The same number `_pipeline_settled` waits before believing a call is late:
#: inside it, a call is overwhelmingly still ringing or still talking.
OUTSTANDING_PROBE_AFTER = PIPELINE_STALL_AFTER

#: And how far back it keeps asking. A row still non-terminal a day later is not something
#: another `get_execution` will fix — the vendor has forgotten the call, or the id we hold
#: never named one — so probing it forever would spend a vendor request per sweep per
#: broken row for the life of the deployment. It is REPORTED instead
#: (`calls_never_finished`), which is the outcome a human can act on.
OUTSTANDING_PROBE_HORIZON = timedelta(hours=24)

#: Rows read per tenant per sweep. Oldest first, so a tenant over the cap makes progress
#: from the end closest to falling past the horizon rather than churning the newest rows.
OUTSTANDING_PROBE_PER_TENANT = 50

#: How long a call the probe asked about and could not move (still running, unreadable, or
#: settled with nothing owed) is left out of later probes (`workers/set_aside.py`). Without
#: it those rows head every read for up to `OUTSTANDING_PROBE_HORIZON`, and a tenant with
#: more of them than the cap never has a newer lost call probed. Two hours is every fourth
#: half-hourly tick: a call that has since ended is still reached the same morning, and a
#: tenant's cap covers four times as many rows across the horizon.
OUTSTANDING_PROBE_SET_ASIDE = timedelta(hours=2)
_OUTSTANDING_SET_ASIDE_SWEEP = "outstanding_probe"

#: Vendor requests this sweep will make in total, across every tenant. The per-tenant cap
#: bounds one tenant; this bounds the SWEEP, which is what keeps a fleet-wide incident from
#: turning one cron tick into thousands of requests against the engine we are already
#: failing to hear from.
#:
#: A sweep that exhausts it stops, ALERTS (a truncated sweep that passed quietly would be
#: the same defect as a truncated listing reporting `complete=True`), and the next sweep
#: resumes after the last tenant this one finished (`fleet_walk.WalkCursor`), so the tail
#: is reached on the following ticks rather than starved until the incident clears.
OUTSTANDING_PROBE_BUDGET = 200

#: A call the ENGINE still calls non-terminal this long after it started. Not a repair —
#: there is nothing to re-drive — but it is the shape of a call burning platform minutes
#: with nobody watching, or of an `engine_call_id` that no longer names anything. Two hours
#: is far past any plausible SMB call.
CALL_ABANDONED_AFTER = timedelta(hours=2)

#: Wall clock one sweep may spend asking the engine. `OUTSTANDING_PROBE_BUDGET` bounds the
#: requests, not the time: two hundred serial probes at `vendor_http.REQUEST_TIMEOUT_S` each
#: is past `WorkerSettings.job_timeout`, and arq then kills the tick before it writes its
#: set-asides, its cursor or its alarm. One probe can still run past the deadline, so it is
#: the fleet walks' budget, which leaves two minutes under `job_timeout` for that.
OUTSTANDING_PROBE_DEADLINE = FLEET_WALK_DEADLINE

#: How long after a call falls past `OUTSTANDING_PROBE_HORIZON` it is still reported, and
#: how long a reported call is set aside from the report. The sweep is half-hourly, so an
#: hour reaches every call through one missed tick; set aside for longer than the window,
#: each is reported once.
EXPIRED_REPORT_WINDOW = timedelta(hours=1)
_EXPIRED_SET_ASIDE_SWEEP = "outstanding_expired"

# A call still non-terminal past the horizon is not asked about again: nothing automatic
# will settle it. Before this report it left the sweep silently, which is how a call that
# was unreadable for its whole horizon (an engine down for a day) disappeared. Placeholder
# rows are left out: the dial path and `_UNCONFIRMED_DIALS_SQL` settle those, with no
# horizon.
_EXPIRED_CALLS_SQL = (
    "SELECT c.id FROM calls c "
    "WHERE COALESCE(c.started_at, c.created_at) <= now() - :horizon "
    "AND COALESCE(c.started_at, c.created_at) > now() - :horizon - :window "
    "AND c.status <> ALL(:terminal) "
    "AND c.engine_call_id NOT LIKE :unconfirmed AND c.engine_call_id ~ :handles "
    "AND NOT (CAST(c.id AS text) = ANY(CAST(:set_aside AS text[]))) "
    "ORDER BY COALESCE(c.started_at, c.created_at) LIMIT :cap"
)

# TWO SHAPES OF UNFINISHED CALL, and both of them are invisible once the execution has
# aged out of the listing window:
#
#   * a row that never reached a terminal status — the terminal webhook was lost, so the
#     call is stuck at `queued`/`ringing`/`in_progress` and NOTHING watches it:
#     `EXTRACTION_OWED_SQL` only asks about calls already recorded `completed`;
#   * a row recorded `completed` whose pipeline did not finish: no usage event, or an
#     extraction owed and never stored. The listing reaches a call by when it STARTED and
#     `_pipeline_settled` believes it late only ten minutes after it ENDED, so a call longer
#     than about twenty minutes is never repaired there. A pipeline stopped at the job
#     timeout (arq does not retry one) after writing the transcript left such a call with no
#     lead and no charge for good.
#
# A call still inside its ten minutes is not a candidate: asked about then, it would read as
# settled and be set aside for `OUTSTANDING_PROBE_SET_ASIDE`.
#
# An unsent CRM event is left out on purpose: a client who adds an endpoint today would have
# every call of the last day run again to announce it.
#
# `status = 'completed'` bounds the second clause rather than `status = ANY(terminal)`, and
# that is the whole reason it is affordable: a `no_answer`, `busy` or `failed` call
# legitimately has no cost and no transcript FOREVER, so the wider predicate would make
# every failed dial in the last 24 hours a candidate on every sweep. Only `completed`
# promises artefacts (TRD §5: cost, recording and transcript populate at `completed`), so
# only `completed` can be missing them.
_OUTSTANDING_CALLS_SQL = (
    "SELECT c.engine_call_id, COALESCE(c.started_at, c.created_at) AS began, c.status "
    "FROM calls c "
    "WHERE COALESCE(c.started_at, c.created_at) < now() - :after "
    "AND COALESCE(c.started_at, c.created_at) > now() - :horizon "
    "AND (c.status <> ALL(:terminal) OR (c.status = 'completed' "
    "  AND COALESCE(c.ended_at, c.created_at) < now() - :after "
    "  AND (NOT EXISTS (SELECT 1 FROM usage_events u WHERE u.call_id = c.id) "
    "    OR (NOT EXISTS (SELECT 1 FROM call_extractions e WHERE e.call_id = c.id) "
    f"      AND {EXTRACTION_OWED_SQL})))) "
    "AND NOT (c.engine_call_id = ANY(CAST(:set_aside AS text[]))) "
    # A dial the engine never named holds our placeholder, which no engine can answer for:
    # asked anyway, it was a 404 counted as `outstanding_probe_incomplete` every sweep for a
    # day. It is adopted when the engine's own record of the call arrives (the listing
    # carries it, `_ADOPT_UNCONFIRMED_DIAL_SQL`), and its contact is settled by the dial
    # path and `campaign_dispatch._reap_stuck_dialing`. The engine is asked about it by our
    # reference instead (`_UNCONFIRMED_DIALS_SQL`).
    "AND c.engine_call_id NOT LIKE :unconfirmed "
    # Only the calls of the engine being asked: another's id means nothing to it (D-1097).
    "AND c.engine_call_id ~ :handles "
    "ORDER BY began LIMIT :cap"
)

# A DIAL WHOSE ANSWER WE LOST AND NOTHING ADOPTED. Its row holds our placeholder and
# `queued` until the engine's record of the call arrives (`_ADOPT_UNCONFIRMED_DIAL_SQL`). If
# the engine never placed it, nothing ever arrives: the call log shows it dialling for ever
# and it holds an outbound line until `ENGINE_LINE_HORIZON`. So the engine is asked by the
# reference we placed the call under (`FindsPlacedCalls`): a call it holds is re-driven
# through the ingest, which adopts the row; none is the proof that nobody was rung, and the
# row is closed `failed` with `dial_lost`, which the owner sees as a call that did not go
# through. Closing by age alone was the alternative and was not taken: the row's age says
# nothing about whether the person was rung.
#
# The placeholder id is kept, so a call the engine lists only later is still adopted, and
# the upsert's terminal guard lets only its `completed` replace `failed`.

#: How long a placeholder row is left before the engine is asked. A dial that went out rings
#: at once (we never book one for later), and a
#: response is lost to a request timeout measured in seconds, so ten minutes is long past
#: both. The same wait the outstanding probe gives a call before asking.
UNCONFIRMED_DIAL_PROBE_AFTER = OUTSTANDING_PROBE_AFTER

#: Rows read per tenant per sweep, oldest first. No upper age bound: the engine's search by
#: reference is not windowed, and the oldest rows are the ones on screen longest.
UNCONFIRMED_DIAL_PROBE_PER_TENANT = 20

# A row whose campaign contact is still `dialing` is left to `campaign_dispatch.
# _reap_stuck_dialing`, which exhausts that contact. Closed `failed` first, the contact would
# reach `_settle_unanswered_dials` and the retry ladder: a second dial to the person.
_UNCONFIRMED_DIALS_SQL = (
    "SELECT c.id FROM calls c "
    "WHERE c.engine_call_id LIKE :unconfirmed AND c.status = 'queued' "
    "AND c.direction = 'outbound' AND c.created_at < now() - :after "
    # Its own id is our placeholder, so the agent it rang through says which engine to ask.
    "AND coalesce(c.engine_agent_ref, '') ~ :handles "
    "AND NOT (c.engine_call_id = ANY(CAST(:set_aside AS text[]))) "
    "AND NOT EXISTS (SELECT 1 FROM campaign_contacts cc "
    "  WHERE cc.last_call_id = c.id AND cc.status = 'dialing') "
    "ORDER BY c.created_at LIMIT :cap"
)

#: Compare-and-set on the placeholder and `queued`, so a row adopted or closed by anything
#: else meanwhile is left as that left it.
_CLOSE_LOST_DIAL_SQL = (
    "UPDATE calls SET status = 'failed', not_placed_reason = 'dial_lost', updated_at = now() "
    "WHERE id = :id AND engine_call_id = :local AND status = 'queued' "
    "AND NOT EXISTS (SELECT 1 FROM campaign_contacts cc "
    "  WHERE cc.last_call_id = calls.id AND cc.status = 'dialing')"
)


async def _placed_call_handle(
    engine: FindsPlacedCalls, tenant_id: UUID, call_id: UUID
) -> str | None:
    """The engine's handle for the call placed under `call_id`, or None when it holds none.
    The search is by our own unique call id, so no other client's call can answer it."""
    async with tenant_session(tenant_id) as session:
        agent_ref = await session.scalar(
            text("SELECT engine_agent_ref FROM calls WHERE id = :id"), {"id": call_id}
        )
    return await engine.find_placed_call(str(call_id), agent_ref=agent_ref)


async def _settle_lost_dial(
    engine_name: str, finder: FindsPlacedCalls, tenant_id: UUID, call_id: UUID
) -> bool:
    """Adopt or close one placeholder row; True when it was closed. Raises when the engine
    could not answer, which leaves the row as it was."""
    handle = await _placed_call_handle(finder, tenant_id, call_id)
    if handle is not None:
        # The listing sweep's job and key: the ingest reads the call, finds our reference
        # on it and adopts the row (`_ADOPT_UNCONFIRMED_DIAL_SQL`).
        await enqueue(
            INGEST_JOB,
            {"engine": engine_name, "execution_id": handle, "source": "reconciliation"},
            job_id=job_id_for(INGEST_JOB, engine_name, handle, "reconcile"),
        )
        record_reconciliation_repair(kind="unconfirmed_dial_found")
        return False
    async with tenant_session(tenant_id) as session:
        closed = rowcount_of(
            await session.execute(
                text(_CLOSE_LOST_DIAL_SQL),
                {"id": call_id, "local": unconfirmed_engine_call_id(call_id)},
            )
        )
    log.warning("unconfirmed_dial_closed", extra={"call_id": str(call_id), "closed": closed})
    return bool(closed)


@sweeps_every_engine
async def reconcile_outstanding_calls(ctx: dict[str, Any]) -> str:
    """Ask the engine about every call whose ending we never heard about.

    The second half of D-31's guarantee of record — see the block comment above for why
    the listing sweep cannot cover it and why this is not a wider window.

    ONE TENANT'S FAILURE IS NOT THE SWEEP'S, and one CALL's is not its tenant's: the same
    shape `reconcile_executions`, `report_stalled_pipeline`, `retention.sweep_tenants` and
    `qa_sampling.draw_for_tenants` all take (R-4). Every counter rides the return string
    and the alert, so a repair count reads as a FLOOR rather than a total.

    AN ENGINE THAT IS NOT ANSWERING is waited out, never acted on. After
    `engine_outage.OUTAGE_STOP_AFTER` unanswered probes in a row the sweep stops asking:
    no row is closed, none is set aside (each is asked again on the next tick rather than
    two hours later), the cursor stays on the first tenant not reached, and no alarm is
    raised here, because `reconcile_executions` and `engine_error_spike` already say the
    engine is down. The calls past the horizon are still reported, from our own rows.
    """
    engine = get_engine()
    # An engine that cannot be asked about a dial by our reference leaves placeholder rows
    # alone: without that answer, closing one would be a guess about whether a person was rung.
    finder = engine if isinstance(engine, FindsPlacedCalls) else None
    handles = handle_pattern(acting_engine_name())
    repaired = 0
    unreached = 0
    abandoned = 0
    lost_closed = 0
    probes = 0
    # Unanswered probes while the sweep went on: isolated failures, alarmed with `unreached`.
    unanswered = 0
    truncated = False
    out_of_time = False
    streak = OutageStreak()
    clock = WalkBudget(OUTSTANDING_PROBE_DEADLINE)
    excluded = await set_aside_ids(_OUTSTANDING_SET_ASIDE_SWEEP)
    reported = await set_aside_ids(_EXPIRED_SET_ASIDE_SWEEP)
    # Asked and not moved: still running, unreadable, or settled with nothing owed.
    unmoved: list[str] = []
    expired: list[tuple[UUID, UUID]] = []
    # Resumed after the last tenant a sweep finished, so a truncated sweep does not leave
    # the same tail of the ordering unprobed every half hour.
    # One engine's walk must not move the place another's left off at.
    cursor = WalkCursor(
        "outstanding_calls" + ("" if engine.name == get_settings().engine else f":{engine.name}")
    )
    for tenant_id in await cursor.order(await callable_tenants()):
        stopped = truncated or streak.stopped
        try:
            async with tenant_session(tenant_id) as session:
                expired.extend(
                    (tenant_id, UUID(str(call_id)))
                    for call_id in (
                        await session.execute(
                            text(_EXPIRED_CALLS_SQL),
                            {
                                "terminal": sorted(TERMINAL_STATUSES),
                                "horizon": OUTSTANDING_PROBE_HORIZON,
                                "window": EXPIRED_REPORT_WINDOW,
                                "unconfirmed": f"{UNCONFIRMED_ENGINE_CALL_PREFIX}%",
                                "handles": handles,
                                "set_aside": reported,
                                "cap": OUTSTANDING_PROBE_PER_TENANT,
                            },
                        )
                    )
                    .scalars()
                    .all()
                )
                if stopped:
                    # Only the report above needs no engine; the probes wait for next tick.
                    continue
                if probes >= OUTSTANDING_PROBE_BUDGET:
                    truncated = True
                    continue
                rows = (
                    await session.execute(
                        text(_OUTSTANDING_CALLS_SQL),
                        {
                            "terminal": sorted(TERMINAL_STATUSES),
                            "after": OUTSTANDING_PROBE_AFTER,
                            "horizon": OUTSTANDING_PROBE_HORIZON,
                            "cap": OUTSTANDING_PROBE_PER_TENANT,
                            "set_aside": excluded,
                            "unconfirmed": f"{UNCONFIRMED_ENGINE_CALL_PREFIX}%",
                            "handles": handles,
                        },
                    )
                ).all()
                lost = (
                    []
                    if finder is None
                    else (
                        await session.execute(
                            text(_UNCONFIRMED_DIALS_SQL),
                            {
                                "unconfirmed": f"{UNCONFIRMED_ENGINE_CALL_PREFIX}%",
                                "after": UNCONFIRMED_DIAL_PROBE_AFTER,
                                "handles": handles,
                                "set_aside": excluded,
                                "cap": UNCONFIRMED_DIAL_PROBE_PER_TENANT,
                            },
                        )
                    )
                    .scalars()
                    .all()
                )
        except Exception:
            # The tenant id, never the exception's payload: a psycopg error string can
            # quote the row that broke it, and these rows are calls (hard rule 6).
            log.exception("outstanding_probe_failed", extra={"tenant_id": str(tenant_id)})
            unreached += 1
            continue
        for engine_call_id, began, status in rows:
            if probes >= OUTSTANDING_PROBE_BUDGET:
                truncated = True
                break
            if streak.stopped:
                break
            if clock.spent():
                truncated = out_of_time = True
                break
            execution_id = str(engine_call_id)
            probes += 1
            try:
                snapshot = await engine.get_execution(execution_id)
            except Exception as exc:
                log.warning(
                    "outstanding_probe_unreadable",
                    extra={"execution_id": execution_id, "engine": engine.name},
                )
                if streak.failed(exc):
                    # The engine did not answer: asked again next tick, not set aside.
                    unanswered += 1
                    continue
                # The honest refusal an adapter raises for an execution the vendor does
                # not hold — a real answer about a real problem, but not one a re-drive
                # fixes, so it is counted rather than acted on.
                unreached += 1
                unmoved.append(execution_id)
                continue
            streak.answered()
            if not snapshot.terminal:
                if datetime.now(UTC) - began >= CALL_ABANDONED_AFTER:
                    abandoned += 1
                unmoved.append(execution_id)
                continue
            if str(status) in TERMINAL_STATUSES and (
                await _pipeline_settled(engine.name, snapshot) == "settled"
            ):
                # THE VERDICT IS NOT RE-DERIVED HERE. A completed call with no cost and no
                # transcript is not necessarily a dropped pipeline — the engine may simply
                # have nothing to give for it — and `_pipeline_settled` is where that
                # question is already answered from the snapshot rather than from what
                # calls in general look like (D-187). Asking it a second way here is how
                # the poller would start re-driving healthy calls, which is the defect its
                # whole history is made of.
                unmoved.append(execution_id)
                continue
            await enqueue(
                INGEST_JOB,
                {
                    "engine": engine.name,
                    "execution_id": execution_id,
                    "raw_status": snapshot.raw_status,
                    "engine_agent_ref": snapshot.engine_agent_ref,
                    "source": "reconciliation",
                },
                # The SAME key the listing sweep uses, so a call that both mechanisms
                # reach cannot be driven twice.
                job_id=job_id_for(INGEST_JOB, engine.name, execution_id, "reconcile"),
            )
            record_reconciliation_repair(kind="outside_listing_window")
            repaired += 1
        for lost_id in lost:
            if truncated or probes >= OUTSTANDING_PROBE_BUDGET:
                truncated = True
                break
            if streak.stopped:
                break
            if clock.spent():
                truncated = out_of_time = True
                break
            probes += 1
            call_id = UUID(str(lost_id))
            try:
                # `lost` is read only when the engine is a finder.
                closed = await _settle_lost_dial(
                    engine.name, cast(FindsPlacedCalls, finder), tenant_id, call_id
                )
            except Exception as exc:
                log.warning(
                    "unconfirmed_dial_unreadable",
                    extra={"call_id": str(call_id), "engine": engine.name},
                )
                if streak.failed(exc):
                    # Unanswered is not "no such call": the row stays queued and is asked
                    # again next tick, never closed on a guess.
                    unanswered += 1
                    continue
                unreached += 1
                closed = False
            else:
                streak.answered()
            lost_closed += closed
            if not closed:
                # Found and re-driven, unreadable, or taken by something else: not asked
                # again until the set-aside lapses.
                unmoved.append(unconfirmed_engine_call_id(call_id))
        if not truncated and not streak.stopped:
            # A tenant cut part-way is not reached, so the next sweep starts with it.
            await cursor.reached(tenant_id)

    engine_down = streak.stopped
    await set_aside(_OUTSTANDING_SET_ASIDE_SWEEP, unmoved, for_=OUTSTANDING_PROBE_SET_ASIDE)
    if expired:
        await set_aside(
            _EXPIRED_SET_ASIDE_SWEEP,
            [str(call_id) for _tenant, call_id in expired],
            for_=EXPIRED_REPORT_WINDOW * 2,
        )
        oldest_tenant, oldest_call = expired[0]
        horizon_h = OUTSTANDING_PROBE_HORIZON.total_seconds() / 3600
        alert(
            "WORKER_STALL",
            "calls_never_finished",
            detail=(
                f"{len(expired)} call(s) passed {horizon_h:.0f}h with no end recorded, so "
                "the engine is no longer asked about them: check each in the engine console "
                "and the worker log for outstanding_probe_unreadable"
            ),
            engine=engine.name,
            tenant_id=str(oldest_tenant),
            call_id=str(oldest_call),
        )
    if abandoned:
        # NOT a repair: there is nothing to re-drive, because the engine says the call has
        # not ended. Either it is genuinely still up hours later — platform minutes burning
        # with nobody watching — or the row's `engine_call_id` no longer names anything the
        # vendor holds. Both need a human; neither is fixed by another sweep.
        alert(
            "WORKER_STALL",
            "calls_never_finished",
            detail=(
                f"{abandoned} call(s) have been non-terminal for over "
                f"{CALL_ABANDONED_AFTER.total_seconds() / 3600:.0f}h and the engine still "
                "reports them unfinished — check the engine console for live calls and the "
                "worker log for outstanding_probe_unreadable"
            ),
            engine=engine.name,
        )
    if engine_down:
        log.warning(
            "outstanding_probe_engine_unavailable",
            extra={"engine": engine.name, "probes": probes, "unanswered": unanswered},
        )
    elif unanswered:
        # Isolated: the engine answered around them, so they are not an outage.
        unreached += unanswered
    if unreached:
        alert(
            "WORKER_DELIVERY",
            "outstanding_probe_incomplete",
            detail=(
                f"{unreached} tenant(s) or call(s) could not be probed, so repaired="
                f"{repaired} is a floor rather than a total — check the worker log for "
                "outstanding_probe_failed, outstanding_probe_unreadable and "
                "unconfirmed_dial_unreadable"
            ),
            engine=engine.name,
        )
    if truncated:
        # A sweep that stopped early and said nothing would be the listing's
        # `complete=True` defect in a second place: the calls past the cut have no other
        # mechanism behind them until they fall past the horizon.
        alert(
            "WORKER_DELIVERY",
            "outstanding_probe_budget_exhausted",
            detail=(
                (
                    f"this sweep spent its {OUTSTANDING_PROBE_DEADLINE.total_seconds():.0f}s "
                    f"after {probes} probe(s): the engine is answering slowly. The next "
                    "sweep resumes where this one stopped"
                )
                if out_of_time
                else (
                    f"more than {OUTSTANDING_PROBE_BUDGET} unfinished calls are outstanding; "
                    "this sweep stopped there and the rest were not probed. That many at once "
                    "is an engine or ingest incident, not a backlog to wait out"
                )
            ),
            engine=engine.name,
        )
    tail = " engine_unavailable=1" if engine_down else ""
    return (
        f"repaired={repaired} probed={probes} unreached={unreached} abandoned={abandoned} "
        f"lost_dials_closed={lost_closed} expired={len(expired)}{tail}"
    )


#: The listing's window in steady state: executions created this long ago or later.
LISTING_WINDOW = timedelta(minutes=30)

#: How far before the last tick that heard the engine a catch-up listing starts: one tick
#: of overlap, for a call the vendor lists a little after it started.
LISTING_OVERLAP = timedelta(minutes=10)

#: The furthest back a catch-up listing reaches. The outstanding probe's horizon, so the two
#: halves of the guarantee give up on the same day; past it the gap is alarmed rather than
#: listed, because a listing is newest first and a page cap would cut the oldest calls.
LISTING_CATCH_UP_MAX = OUTSTANDING_PROBE_HORIZON

# When the last listing tick heard the engine, as epoch seconds. A hint in Redis: a lost
# key falls back to `LISTING_WINDOW`, which is how the sweep always ran.
_LISTING_HEARD_KEY = "whyb:reconcile:listing-heard:{engine}"


async def _listing_since(engine_name: str, now: datetime) -> tuple[datetime, bool]:
    """Where this tick's listing starts, and whether the catch-up was cut at its maximum.

    A FIXED WINDOW LOST CALLS TO AN OUTAGE. An inbound call has no row of ours until its
    first delivery is ingested, so the outstanding probe cannot ask about it and this listing
    is its only recovery. With the window fixed at thirty minutes, an engine down for longer
    left every call that started during it outside every later listing: the vendor's webhook
    retries end after about 8½ hours (`engine_webhooks` module docstring) and an ingest that
    could not read the engine gave up after its ladder. So the listing starts where the last
    tick that heard the engine left off, and only steady state uses the fixed window.
    """
    since = now - LISTING_WINDOW
    try:
        raw = await get_redis().get(_LISTING_HEARD_KEY.format(engine=engine_name))
    except Exception as exc:
        log.warning("reconciliation_watermark_unreadable", extra={"error": type(exc).__name__})
        return since, False
    if raw is None:
        return since, False
    try:
        heard = datetime.fromtimestamp(float(raw), UTC)
    except (TypeError, ValueError, OverflowError):
        return since, False
    since = min(since, heard - LISTING_OVERLAP)
    floor = now - LISTING_CATCH_UP_MAX
    if since < floor:
        return floor, True
    return since, False


async def _remember_listing_heard(engine_name: str, at: datetime) -> None:
    try:
        await get_redis().set(
            _LISTING_HEARD_KEY.format(engine=engine_name),
            str(at.timestamp()),
            ex=int((LISTING_CATCH_UP_MAX + timedelta(days=1)).total_seconds()),
        )
    except Exception as exc:
        log.warning("reconciliation_watermark_unwritable", extra={"error": type(exc).__name__})


@sweeps_every_engine
async def reconcile_executions(ctx: dict[str, Any]) -> str:
    """The guarantee of record (D-31), not a safety net.

    A vendor's webhook retry, where it exists at all, is unspecified in every dimension that
    would let us rely on it — no count, no schedule, no ceiling, and no statement that it
    ever gives up other than by silence — so a delivery lost to a deploy is still a call
    that may never be mentioned again, and a mechanism whose bound is unpublished cannot be
    the guarantee of record. What a retry DOES bind is the receiver, which must be
    idempotent under redelivery rather than merely tolerant of it: `voice-runtime` keys the
    inbox on the `(execution_id, raw_status)` PAIR, never on the execution id, or the
    vendor's own retry of `completed` is discarded as a duplicate of `queued`.

    So: this runs every 10 minutes, lists executions since the last window, and re-drives
    anything the post-call pipeline has not actually finished (`_pipeline_settled`). Every
    repair it makes is a call something dropped — which is why it emits a metric rather
    than passing quietly, and why the metric names WHICH of the two drops it was.

    And it reports what it could NOT see. The listing is one window onto lost calls, so an
    adapter that cannot vouch for having read all of it (`ExecutionListing.complete`)
    turns this tick into an incident: see the alert below.

    IT IS NOT THE ONLY WINDOW, and saying it was is what let D-242 through. The listing is
    filtered on when an execution was CREATED, so a call that runs longer than the window
    has fallen out of it before it ever ends. `reconcile_outstanding_calls` is the second
    half: it asks the engine directly about every call row we hold that has not reached a
    terminal status, which needs no vendor filter and covers a call of any length.

    A REPAIR THAT FAILS IS RE-DRIVEN ON THE NEXT TICK. The ARQ job id below is fixed per
    execution, which refuses a second repair while one is queued or running, and the ingest
    keeps no result once it finishes (`settings.RESULT_WINDOW_S`), so a repair that failed
    does not hold the id for an hour while the window moves past the execution.

    AN ENGINE THAT IS NOT ANSWERING is one alarm per tick (`reconciliation_fetch_failed`),
    and the window does not move while it lasts: the next tick that hears the engine lists
    from where the last one that did left off (`_listing_since`), up to
    `LISTING_CATCH_UP_MAX`.
    """
    engine = get_engine()
    now = datetime.now(UTC)
    since, capped = await _listing_since(engine.name, now)
    try:
        listing = await engine.list_executions(since=since)
    except Exception as exc:  # engine down: the next tick retries, from the same `since`
        alert(
            "WORKER_DELIVERY",
            "reconciliation_fetch_failed",
            detail=(
                "the voice platform is not answering; calls are listed again from the last "
                "tick that heard it once it answers"
                if engine_unavailable(exc)
                else type(exc).__name__
            ),
            engine=engine.name,
            episode=engine.name,
        )
        return "engine_unavailable"
    await _remember_listing_heard(engine.name, now)
    if capped:
        alert(
            "WORKER_DELIVERY",
            "reconciliation_listing_incomplete",
            detail=(
                "the engine was not heard for longer than "
                f"{LISTING_CATCH_UP_MAX.total_seconds() / 3600:.0f}h, so this listing starts "
                f"there: calls that started before {since.astimezone(IST):%d %b %H:%M} IST "
                "and whose deliveries "
                "never arrived are not listed. Compare the engine console's call log with ours."
            ),
            engine=engine.name,
        )

    # A LISTING THAT MIGHT HAVE BEEN CUT SHORT IS AN INCIDENT, NOT A DETAIL. Everything
    # this job repairs is a call whose webhook was lost, so an execution missing from the
    # listing is a call that no other mechanism will ever mention: no lead, no usage
    # event, no recording, and no error anywhere. The adapter cannot always know whether
    # the vendor truncated — their pagination contract IS published now (`page_number` /
    # `page_size` up to 50, and a `has_more` flag to loop on:
    # `bolna-findings/mirror/pages/api-reference/pagination.md:13-14,50`, which this
    # comment used to say did not exist), but a page that arrives WITHOUT the documented
    # flag is exactly the shape that could be hiding rows — so it says
    # `complete=False` with a reason and the decision to be loud is taken HERE — this is
    # the only caller, and a signal nobody reads is not a signal. It does NOT abort the
    # tick: the executions we DID get are still worth repairing.
    if not listing.complete:
        reason = listing.incomplete_reason or "unknown"
        alert(
            "WORKER_DELIVERY",
            "reconciliation_listing_incomplete",
            detail=(
                f"the engine listing may be truncated ({reason}): "
                f"{len(listing.snapshots)} executions over {listing.pages_fetched} page(s). "
                "Executions beyond it are unrecoverable — widen the window or confirm "
                "the engine's pagination (OPERATIONS §2 gate 6)."
            ),
            engine=engine.name,
        )
        record_reconciliation_listing_incomplete(reason=reason)

    snapshots = listing.snapshots
    repaired = 0
    unreached = 0
    examined = 0
    for snapshot in snapshots:
        if not snapshot.billable_ready:
            continue
        examined += 1
        # ONE EXECUTION'S FAILURE IS NOT THE SWEEP'S (R-4). This loop had no `try`, so a
        # single tenant's probe error — a connection reset, a pool timeout, an RLS/GUC
        # problem — ended the sweep for every execution BEHIND it in the listing and took
        # the job down with it. The listing is D-31's guarantee of record, the only
        # mechanism that recovers a webhook Bolna never delivered, and the failure was
        # silent: the two `alert()` calls above cover the listing FETCH and listing
        # INCOMPLETENESS, neither of which is an exception in here. A transient fault
        # self-heals on the next tick's overlapping window; a persistent one on a tenant
        # sitting early in the vendor's ordering means the guarantee quietly stops
        # guaranteeing with the console green.
        #
        # Same shape as `dispatcher.report_stalled_pipeline`, `retention.sweep_tenants`
        # and `qa_sampling.draw_for_tenants`: per-item `try`, an `unreached` counter, and
        # the counter on both the return string and the alert body so the repair count
        # reads as a FLOOR rather than a total.
        try:
            verdict = await _pipeline_settled(engine.name, snapshot)
            if verdict == "settled":
                continue
            await enqueue(
                INGEST_JOB,
                {
                    "engine": engine.name,
                    "execution_id": snapshot.engine_call_id,
                    "raw_status": snapshot.raw_status,
                    "engine_agent_ref": snapshot.engine_agent_ref,
                    "source": "reconciliation",
                    # The row itself, sealed, for an engine that cannot serve every call
                    # by id (`engine_delivery.seal_listing`); `{}` for every other engine.
                    **seal_listing(engine, snapshot),
                },
                job_id=job_id_for(INGEST_JOB, engine.name, snapshot.engine_call_id, "reconcile"),
            )
        except Exception:
            # The execution id, never the exception's payload: a psycopg error string can
            # quote the row that broke it, and these rows are calls (hard rule 6). The id
            # is the engine's own opaque handle and is what a poller re-run needs.
            log.exception(
                "reconciliation_probe_failed",
                extra={"execution_id": snapshot.engine_call_id, "engine": engine.name},
            )
            unreached += 1
            continue
        record_reconciliation_repair(kind=verdict)
        repaired += 1

    if repaired:
        log.warning("reconciliation_repaired", extra={"count": repaired})
    if unreached:
        # LOUD, because the alternative is the failure mode this whole block exists to
        # remove. A sweep that skipped executions reports a SMALLER repair count, which
        # reads exactly like a healthy fleet — an alarm that fails towards silence is
        # worse than no alarm.
        alert(
            "WORKER_DELIVERY",
            "reconciliation_probe_incomplete",
            detail=(
                f"{unreached} of {examined} execution(s) could not be probed or "
                f"re-driven, so repaired={repaired} is a floor rather than a total. "
                "Their calls are recoverable only while they stay inside the 30-minute "
                "listing window — check the worker log for reconciliation_probe_failed."
            ),
            engine=engine.name,
        )
    tail = f" unreached={unreached}" if unreached else ""
    if not listing.complete:
        # The return value is what an operator reads in the job log; a bare
        # "repaired=0" on a truncated listing reads as "all quiet", which is the exact
        # misreading this slice exists to remove.
        return (
            f"repaired={repaired}{tail} listing_incomplete={listing.incomplete_reason or 'unknown'}"
        )
    return f"repaired={repaired}{tail}"


__all__ = [
    "EXTRACTION_OWED_SQL",
    "INGEST_JOB",
    "PIPELINE_STALL_AFTER",
    "POSTCALL_JOB",
    "TRANSIENT_ENGINE_CODES",
    "ReconcileVerdict",
    "book_asked_callback",
    "callable_tenants",
    "ingest_engine_event",
    "load_moments_brief",
    "queue_language_pass",
    "reconcile_executions",
    "reconcile_outstanding_calls",
    "run_post_call_pipeline",
]
