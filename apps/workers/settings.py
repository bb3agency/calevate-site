"""ARQ worker settings.

Run: uv run arq apps.workers.settings.WorkerSettings

Every job is idempotent and keyed (post-call work is keyed by call_id) and retries 3 times
with exponential backoff.

Windows: set the selector loop policy at import time. psycopg's async driver cannot run
on the default ProactorEventLoop (`tests/conftest.py`, `scripts/seed_dev.py`); without
this, every cron that opens Postgres fails and outbox mail — including the admin OTP —
never leaves `pending`.

**THERE IS NO ARQ DEAD-LETTER QUEUE, and this docstring used to say there was** (P6.5).
The sentence promised "lands in a DLQ with an alert on exhaustion", and two more modules
repeated it. What actually exists is the OUTBOX's `status='failed'`, which is fully wired
— an ops replay action, a depth metric, an audit note — but that covers the ENQUEUE leg.
On the EXECUTION leg, an arq job that exhausts its ladder is `zrem`'d off the queue,
written to a result key for `keep_result` seconds, and gone: nothing in `apps/` or
`scripts/` reads an arq result key, a job status or a failed-job set.

**So the alert is not a property of the queue; it is a property of each job**, and the
shape every job that matters uses is the one `qa_sampling.draw_qa_samples` spells out —
`if attempt < WORKER_MAX_TRIES: raise Retry(...)`, else `alert(...)` and then RAISE, because
returning would file the tick as a success with a number in it that nobody reads. A job
that does not make that pair of gestures fails in silence, whatever this file says.

**AND THAT SENTENCE HAD TWO HOLES IN IT, because it assumed the job's code runs.** Read
off the installed `arq.worker.Worker.run_job`, there are two terminal states where it does
not, and on both of them a per-job `alert()` is structurally unreachable:

* an enqueue for a name no worker registers — `logger.warning('job %s, function %r not
  found')` and `job_failed(...)`, before the function is ever looked up successfully;
* `job_try > max_tries` — `logger.warning('%6.2fs ! %s max retries %d exceeded')` and
  `finish_failed_job(...)`, checked BEFORE `on_job_start`, so the ladder's last rung is a
  pickup the job never sees. Every job that raises `Retry` up to its budget ends here, and
  so does any cron cancelled at `job_timeout` three times running — which is
  `apply_retention` gone until tomorrow with nothing but a log line.

`ARQ_TERMINAL_MESSAGES` and `install_arq_terminal_alerter` below close both by routing
arq's own two warnings into the one `alert()`. That is a call site, not a mechanism: it
stores nothing and touches neither Postgres nor Redis, which is what keeps it working on
the night the thing it is reporting is the queue.

Building a real DLQ was weighed and is not what P6.5 asked for: it would mean a second
durable store for failures beside the outbox we already have, and "one way per problem"
says the answer is to make the nine jobs alert rather than to add a tenth mechanism. The
one thing a DLQ would have bought that per-job alerting does not is REPLAY, and the jobs
here are crons — the next tick is the replay.

**Tolerant boot** (BACKEND-PATTERNS §2): workers hard-require only DB + Redis. A
missing provider key must NOT crash-loop every queue — the extractor falls back to the
offline implementation and completeness is reported at `/healthz/ready` instead. A
worker that refuses to start because Sarvam is unconfigured takes down recording
copies and metering too, which is a far worse failure than degraded extraction.
"""

import asyncio
import logging
import os
import socket
import sys
from collections.abc import Mapping
from contextlib import suppress
from datetime import timedelta
from typing import Any, Final

# Must run before arq creates its loop. Same policy as tests/conftest.py.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from arq import cron, func
from arq.cron import CronJob
from arq.worker import Function
from whyb_shared.calling_window import IST

from apps.api.admin.health import BOARD_REFRESH_S as CLIENT_HEALTH_REFRESH_S
from apps.api.core.alert_admission import close_admission
from apps.api.core.alerting import alert
from apps.api.core.fx import fx_scope
from apps.api.core.logging import ARQ_JOB_FAILED_TEMPLATE, configure_logging, get_logger
from apps.api.core.observability import (
    init_observability,
    shutdown_tracing,
    traced_job,
    tracing_enabled,
)
from apps.api.core.platform_config import refresh as refresh_platform_config
from apps.api.core.platform_config import start_config_refresher, stop_config_refresher
from apps.api.core.queue import (
    BULK_CONSUMER_REFRESH_S,
    BULK_JOBS,
    BULK_QUEUE,
    DEFAULT_QUEUE,
    WORKER_JOB_TIMEOUT_S,
    WORKER_MAX_TRIES,
    advertise_bulk_consumer,
    close_queue,
    redis_settings,
    withdraw_bulk_consumer,
)
from apps.api.core.redis import close_redis
from apps.api.core.settings import (
    get_settings,
    runtime_config_missing_keys,
    settings_scope,
    validate_bootstrap_env,
)
from apps.api.db.session import get_engine
from apps.api.live.capture import LIVE_DRAIN_S, drain_in_flight, install_change_capture
from apps.api.ops.call_words_store import refresh_call_words
from apps.api.ops.fx_rates import start_fx_refresher, stop_fx_refresher
from apps.api.ops.pricing_snapshot import start_pricing_refresher, stop_pricing_refresher
from apps.api.ops.spoken_style_store import refresh_spoken_style
from apps.api.reliability.service import OUTBOX_CLAIM_LEASE
from apps.workers.account_closure import (
    SWEEP_MINUTE as ERASURE_FILING_MINUTE,
)
from apps.workers.account_closure import notify_account_closed, sweep_due_erasures
from apps.workers.action_audit import record_action_invocation
from apps.workers.agent_engine_retirement import sweep_agent_engine_retirement
from apps.workers.agent_test_conversations import (
    improve_agent_test_run,
    run_agent_test_conversations,
)
from apps.workers.alerts import sweep_alert_clears
from apps.workers.api_requests import (
    FLUSH_SECOND as API_REQUESTS_FLUSH_SECOND,
)
from apps.workers.api_requests import (
    SWEEP_HOUR as API_REQUESTS_SWEEP_HOUR,
)
from apps.workers.api_requests import (
    SWEEP_MINUTE as API_REQUESTS_SWEEP_MINUTE,
)
from apps.workers.api_requests import flush_api_requests, sweep_api_requests
from apps.workers.auth_email import deliver_auth_email
from apps.workers.billing import FEE_SWEEP_MINUTE, issue_platform_fees
from apps.workers.bolna_keys import check_bolna_keys, push_bolna_keys
from apps.workers.bolna_trial_line import check_bolna_trial_line, converge_bolna_trial_line
from apps.workers.business_copy import (
    generate_business_copy,
    queue_upgrade_on_start,
    sweep_business_copies,
    upgrade_business_copies,
)
from apps.workers.business_outcomes_draft import draft_business_outcomes
from apps.workers.business_type import apply_business_type
from apps.workers.call_line_requests import notify_call_lines_request
from apps.workers.call_mistake_watch import SWEEP_MINUTE as CALL_MISTAKE_WATCH_MINUTE
from apps.workers.call_mistake_watch import watch_call_mistakes
from apps.workers.call_quality_recheck import recheck_call_quality
from apps.workers.call_timeline import fetch_call_timeline
from apps.workers.call_translation import (
    BACKFILL_MINUTE as TRANSLATION_BACKFILL_MINUTE,
)
from apps.workers.call_translation import backfill_call_translations, translate_call_job
from apps.workers.caller_embeddings import CALLER_EMBED_MINUTES, embed_caller_chunks
from apps.workers.caller_help import judge_caller_help
from apps.workers.caller_memory_refile import refile_caller_memories
from apps.workers.campaign_archive_notice import notify_campaign_archived
from apps.workers.campaign_dispatch import TICK_SECONDS, dispatch_campaign_tick
from apps.workers.campaign_engine_agents import sweep_campaign_engine_agents
from apps.workers.campaign_improve import campaign_improve
from apps.workers.campaign_script import draft_campaign_script, draft_line_script
from apps.workers.campaign_whatsapp_follow_up import write_campaign_whatsapp_follow_up
from apps.workers.carrier_accounts import CHECK_HOUR_IST as CARRIER_ACCOUNT_HOUR
from apps.workers.carrier_accounts import CHECK_MINUTE as CARRIER_ACCOUNT_MINUTE
from apps.workers.carrier_accounts import check_carrier_accounts, create_carrier_account
from apps.workers.carrier_balance import BALANCE_MINUTES as CARRIER_BALANCE_MINUTES
from apps.workers.carrier_balance import BALANCE_SECOND as CARRIER_BALANCE_SECOND
from apps.workers.carrier_balance import watch_carrier_balance
from apps.workers.carrier_charges import CHECK_HOUR as CARRIER_CHARGE_HOUR
from apps.workers.carrier_charges import CHECK_MINUTE as CARRIER_CHARGE_MINUTE
from apps.workers.carrier_charges import check_carrier_charges, read_carrier_charge
from apps.workers.carrier_complaints import (
    DEADLINE_MINUTE as COMPLAINT_DEADLINE_MINUTE,
)
from apps.workers.carrier_complaints import (
    SWEEP_HOUR as COMPLAINT_SWEEP_HOUR,
)
from apps.workers.carrier_complaints import (
    SWEEP_MINUTE as COMPLAINT_SWEEP_MINUTE,
)
from apps.workers.carrier_complaints import (
    check_complaint_deadlines,
    settle_carrier_complaint,
    sweep_carrier_complaints,
)
from apps.workers.carrier_reconcile import (
    LIVE_SWEEP_MINUTES as PLIVO_LIVE_SWEEP_MINUTES,
)
from apps.workers.carrier_reconcile import (
    QUEUED_SWEEP_SECOND as PLIVO_QUEUED_SWEEP_SECOND,
)
from apps.workers.carrier_reconcile import (
    RECONCILE_HOURS as PLIVO_RECONCILE_HOURS,
)
from apps.workers.carrier_reconcile import (
    RECONCILE_MINUTE as PLIVO_RECONCILE_MINUTE,
)
from apps.workers.carrier_reconcile import (
    reconcile_plivo_calls,
    sweep_plivo_live_calls,
    sweep_plivo_queued_calls,
)
from apps.workers.carrier_signing import KEEP_SECONDS as CARRIER_SIGNING_SECONDS
from apps.workers.carrier_signing import keep_carrier_signing
from apps.workers.client_actions import run_after_call_actions, run_client_action
from apps.workers.client_health import refresh_client_health
from apps.workers.comp_notices import notify_comp
from apps.workers.company_training_draft import draft_company_training
from apps.workers.copilot_jobs import run_copilot_job
from apps.workers.copilot_memory import DISTILL_HOUR, DISTILL_MINUTE, distil_copilot_memories
from apps.workers.copilot_plans import resume_copilot_plans, run_copilot_plan
from apps.workers.copilot_quality import ALARM_MINUTE as COPILOT_QUALITY_MINUTE
from apps.workers.copilot_quality import alarm_copilot_quality
from apps.workers.copilot_routines import fire_due_routines
from apps.workers.copilot_transcript import (
    TRANSCRIPT_SWEEP_MINUTE,
    sweep_ended_conversations,
)
from apps.workers.core_labels import name_core_details
from apps.workers.credit_expiry import expire_credit_lots, notify_credit_lapsing
from apps.workers.dial_recall import recall_queued_dials
from apps.workers.dispatcher import (
    ERASURE_PROBE_MINUTE,
    REGISTERED_JOBS,
    dispatch_outbox,
    report_overdue_erasures,
    report_stalled_pipeline,
    sweep_expired,
)
from apps.workers.dnc_recall import recall_dials_for_dnc
from apps.workers.email_events import record_email_event
from apps.workers.engine_erasure_requests import send_engine_erasure_request
from apps.workers.engine_reconciliation import SWEEP_MINUTES, sweep_engine_drift
from apps.workers.engine_switch import (
    move_agent_to_engine,
    move_agents_to_engine,
    refresh_left_engine_agent,
    resume_engine_switch,
    settle_left_engine_agents,
)
from apps.workers.extraction_reread import (
    REREAD_SWEEP_MINUTES,
    reread_call_extraction,
    sweep_failed_extractions,
)
from apps.workers.field_reason_refresh import refresh_field_reason
from apps.workers.field_suggestions import rebuild_collect, suggest_lead_details
from apps.workers.first_run import (
    hear_first_run_recording,
    switch_on_first_notice,
    write_first_run_questions,
)
from apps.workers.fleet_walk import WalkShape, bounded, every_tick, fleet_wide
from apps.workers.follow_ups import (
    TICK_SECOND as FOLLOW_UP_TICK_SECOND,
)
from apps.workers.follow_ups import (
    drive_follow_up_run,
    follow_up_call_ended,
    follow_up_tick,
)
from apps.workers.forwarding import (
    FORWARDING_SWEEP_MINUTE,
    hang_up_forwarding_test,
    send_save_number_message,
    settle_forwarding_test,
    sweep_forwarded_lines,
)
from apps.workers.fx_pull import PULL_MINUTES, pull_fx_rate
from apps.workers.gap_topics import name_gap_topics
from apps.workers.handover_shifts import PUSH_MINUTES as HANDOVER_PUSH_MINUTES
from apps.workers.handover_shifts import push_handover_shifts
from apps.workers.healer import SCORE_MINUTES, healer_sweep, run_healer, score_agent_health
from apps.workers.hot_facts import SWEEP_HOUR as HOT_FACTS_SWEEP_HOUR
from apps.workers.hot_facts import SWEEP_MINUTE as HOT_FACTS_SWEEP_MINUTE
from apps.workers.hot_facts import recompute_hot_facts, sweep_hot_facts
from apps.workers.inbound_cutover import apply_inbound_credit_state
from apps.workers.interrupted_work import SWEEP_MINUTES as INTERRUPTED_SWEEP_MINUTES
from apps.workers.interrupted_work import end_interrupted_work
from apps.workers.invoices import ISSUE_HOUR_IST, ISSUE_MINUTE, issue_invoices
from apps.workers.job_failure import alert_unreported_failure
from apps.workers.job_notes_live import put_job_notes_live
from apps.workers.kb_aggregation import (
    DIGEST_HOUR,
    DIGEST_MINUTE,
    DIGEST_WEEKDAY,
    send_agent_knowledge_digests,
)
from apps.workers.kb_embeddings import EMBED_MINUTES, embed_knowledge_chunks
from apps.workers.kb_gloss import GLOSS_MINUTES, write_knowledge_glosses
from apps.workers.kb_index import index_knowledge
from apps.workers.kb_index_sync import INDEX_SYNC_MINUTES, sync_knowledge_index
from apps.workers.kb_ingest import SWEEP_MINUTES as KB_UPLOAD_SWEEP_MINUTES
from apps.workers.kb_ingest import (
    delete_kb_upload_objects,
    ingest_kb_source,
    publish_kb_source,
    sweep_kb_uploads,
)
from apps.workers.kb_read import read_kb_upload
from apps.workers.kb_teach import run_kb_teaching
from apps.workers.kyc_notices import (
    OVERDUE_MINUTES as KYC_OVERDUE_MINUTES,
)
from apps.workers.kyc_notices import (
    alarm_overdue_kyc_reviews,
    notify_kyc_decision,
)
from apps.workers.kyc_owner_id_purge import PURGE_HOUR, PURGE_MINUTE, sweep_abandoned_owner_ids
from apps.workers.lead_fields_draft import draft_lead_fields
from apps.workers.live_apply import (
    apply_live_agent,
    apply_live_settings,
    apply_platform_prompt_on_start,
    resume_live_apply,
)
from apps.workers.loop_wake import wake_call_loop
from apps.workers.maintenance import (
    TICK_SECONDS as MAINTENANCE_TICK_SECONDS,
)
from apps.workers.maintenance import (
    maintenance_tick,
    notify_maintenance,
)
from apps.workers.moved_engine_agents import retire_moved_engine_agent
from apps.workers.new_numbers import CHECK_MINUTES as NUMBER_APPLICATION_MINUTES
from apps.workers.new_numbers import (
    check_number_application_now,
    check_number_applications,
    notify_new_number,
    send_number_papers,
)
from apps.workers.notifications import (
    notify_campaign_finished,
    notify_hot_lead,
    release_held_alerts,
    send_alert_sample,
)
from apps.workers.number_holds import SWEEP_MINUTE as NUMBER_HOLD_SWEEP_MINUTE
from apps.workers.number_holds import (
    notify_number_hold,
    settle_number_holds,
    sweep_number_holds,
)
from apps.workers.number_rental import (
    meter_number_rentals,
    reconcile_engine_numbers,
    renew_number_rentals,
)
from apps.workers.onboarding_completion import (
    SWEEP_MINUTE as ONBOARDING_SWEEP_MINUTE,
)
from apps.workers.onboarding_completion import (
    SWEEP_SECOND as ONBOARDING_SWEEP_SECOND,
)
from apps.workers.onboarding_completion import complete_finished_onboardings
from apps.workers.opening_notices import (
    refresh_account_notices,
    weave_holder_opening_notices,
    weave_opening_notices,
)
from apps.workers.opening_sound import make_opening_sound
from apps.workers.outbound_webhooks import deliver_outbound_webhook, retry_outbound_deliveries
from apps.workers.outbox_consumer import consume_outbox_once
from apps.workers.own_loop_heal import WATCH_MINUTES as OWN_CALL_SERVICE_MINUTES
from apps.workers.own_loop_heal import watch_own_call_service
from apps.workers.own_model_prompt import MEASURE_MINUTE as PROMPT_MEASURE_MINUTE
from apps.workers.own_model_prompt import measure_own_model_prompts
from apps.workers.owner_digest import MORNING_HOUR as OWNER_DIGEST_MORNING_HOUR
from apps.workers.owner_digest import MORNING_MINUTE as OWNER_DIGEST_MORNING_MINUTE
from apps.workers.owner_digest import SEND_HOUR as OWNER_DIGEST_HOUR
from apps.workers.owner_digest import SEND_MINUTE as OWNER_DIGEST_MINUTE
from apps.workers.owner_digest import send_morning_digests, send_owner_digests
from apps.workers.pinned_facts import recompile_pinned_facts
from apps.workers.pip_notes import (
    SWEEP_HOURS as PIP_NOTES_SWEEP_HOURS,
)
from apps.workers.pip_notes import (
    SWEEP_MINUTE as PIP_NOTES_SWEEP_MINUTE,
)
from apps.workers.pip_notes import detect_pip_notes, sweep_pip_notes
from apps.workers.pipecat_cloud_secrets import push_pipecat_cloud_secrets
from apps.workers.pipeline import (
    ingest_engine_event,
    reconcile_executions,
    reconcile_outstanding_calls,
    run_post_call_pipeline,
)
from apps.workers.plivo_hygiene import sweep_plivo_account
from apps.workers.plivo_reads import (
    check_carrier_prices,
    look_up_campaign_lines,
    sweep_carrier_recordings,
)
from apps.workers.profile_wording import write_profile_wording
from apps.workers.push_alerts import send_push, sweep_phone_alerts
from apps.workers.qa_sampling import draw_qa_samples
from apps.workers.rate_card_notice import (
    fan_out_rate_card_notice,
    notify_rate_card_change,
)
from apps.workers.razorpay_jobs import (
    AUTO_RECHARGE_MINUTES,
    RECONCILE_HOUR_IST,
    RECONCILE_MINUTE,
    reconcile_razorpay,
    send_payment_notice,
    sweep_auto_recharge,
)
from apps.workers.recording_watch import (
    RECORDING_WATCH_MINUTE,
    recopy_call_recording,
    report_missing_recordings,
)
from apps.workers.referral_rewards import credit_referral_reward
from apps.workers.retention import (
    apply_retention,
    execute_deletion_request,
    execute_tenant_erasure,
    prune_reliability_tables,
)
from apps.workers.retired_line_strip import strip_retired_example_lines
from apps.workers.script_heal import SWEEP_MINUTE as SCRIPT_HEAL_SWEEP_MINUTE
from apps.workers.script_heal import repair_holder_script, sweep_script_heal
from apps.workers.script_sim_gate import try_script_draft
from apps.workers.speech_heal import heal_agent_speech, heal_speech_habits
from apps.workers.starter_steps import write_starter_steps
from apps.workers.step_outcomes import SWEEP_MINUTE as STEP_OUTCOMES_SWEEP_MINUTE
from apps.workers.step_outcomes import sweep_step_outcomes, write_step_outcomes
from apps.workers.teach_questions import draft_teach_question
from apps.workers.team_alerts import deliver_team_alert, send_team_contact_code
from apps.workers.tls_expiry import check_tls_expiry
from apps.workers.topup_settlement import SETTLEMENT_MINUTES, sweep_topup_settlement
from apps.workers.trial_notices import (
    ENDING_SWEEP_MINUTE,
    notify_trial_minutes_used,
    notify_trial_started,
    send_trial_ending_notices,
)
from apps.workers.trials import sweep_trials
from apps.workers.voice_calls import PRUNE_HOUR as VOICE_CALL_PRUNE_HOUR
from apps.workers.voice_calls import PRUNE_MINUTE as VOICE_CALL_PRUNE_MINUTE
from apps.workers.voice_calls import SWEEP_MINUTES as VOICE_CALL_SWEEP_MINUTES
from apps.workers.voice_calls import (
    prune_voice_calls,
    settle_carrier_event,
    sweep_voice_calls,
)
from apps.workers.voice_catalogue import REFRESH_MINUTE, refresh_voice_catalogue
from apps.workers.voice_loop_watch import READ_SECONDS as VOICE_LOOP_READ_SECONDS
from apps.workers.voice_loop_watch import WATCH_MINUTES as VOICE_LOOP_WATCH_MINUTES
from apps.workers.voice_loop_watch import read_voice_loop, watch_voice_loop
from apps.workers.voice_server_watch import WATCH_MINUTES as VOICE_SERVER_WATCH_MINUTES
from apps.workers.voice_server_watch import watch_voice_server
from apps.workers.wallet_alerts import notify_low_balance
from apps.workers.warm_hand_over import settle_warm_hand_over
from apps.workers.webhook_watch import WATCH_MINUTES, watch_webhooks
from apps.workers.webhooks_breaker import (
    BREAKER_SWEEP_MINUTE,
    notify_endpoint_paused,
    pause_failing_endpoints,
)
from apps.workers.webhooks_feed import (
    FEED_SWEEP_HOUR,
    FEED_SWEEP_MINUTE,
    sweep_integration_events,
)
from apps.workers.weekly_summary import (
    SUMMARY_HOUR,
    SUMMARY_MINUTE,
    SUMMARY_WEEKDAY,
    write_weekly_summaries,
)
from apps.workers.whatsapp import escalate_campaign_contact, notify_hot_lead_whatsapp
from apps.workers.whatsapp_meta import (
    check_whatsapp_template,
    check_whatsapp_token,
    ingest_whatsapp_event,
    seed_whatsapp_templates,
)

log = get_logger(__name__)

# `traced_job` is what makes the trace survive Redis: it pops the W3C traceparent the
# enqueue side put in the job payload and opens the worker's span as a CHILD of the
# request that queued the work. Without it a post-call trace would start at the worker
# and the queue wait — usually the largest slice of the "lead visible in 2 minutes"
# budget — would be invisible.
#
# It wraps at IMPORT time and costs nothing when tracing is off (one global read), so
# there is no configuration under which the two lists disagree about which jobs exist.
# `functools.wraps` inside it preserves `__qualname__`, which is the name arq registers
# and the name every producer enqueues by — a mismatch here would DLQ every job.
#
# `consume_outbox_once` sits inside it and is a no-op for a job the outbox did not
# publish; for one it did, a re-publish of a message whose run already succeeded is
# skipped. `alert_unreported_failure` alarms on a run that raises past arq's retry rules
# without having called `alert()` (crons get it in `_cron`).
FUNCTIONS: list[Any] = [
    traced_job(alert_unreported_failure(consume_outbox_once(fn)))
    for fn in (
        ingest_engine_event,
        # The forwarding test's settlement and its legs' hang-up, deferred from the place
        # (`apps/api/forwarding/testing.py`), and the "save our number" WhatsApp from the
        # outbox (D-746).
        settle_forwarding_test,
        hang_up_forwarding_test,
        send_save_number_message,
        # Clients' own WhatsApp (D-784): Meta's webhook events, applied per client, and the
        # standard templates submitted to a newly connected account (from the outbox).
        ingest_whatsapp_event,
        seed_whatsapp_templates,
        # Resend's bounce, complaint and suppression reports, per address (D-1130).
        record_email_event,
        # A pending template's verdict read from Meta once review should be over.
        check_whatsapp_template,
        # A business token's expiry: the owner asked to reconnect before it, then marked.
        check_whatsapp_token,
        # An assistant background job (D-694), from the outbox (`copilot/jobs.create_job`).
        run_copilot_job,
        # An approved Pip plan (D-893), from the outbox (`copilot/plans.approve`).
        run_copilot_plan,
        # A custom business's one AI draft of its lead fields (founder decision 15), from
        # the outbox (`agents/lead_fields.request_draft`).
        draft_lead_fields,
        name_core_details,
        write_starter_steps,
        write_profile_wording,
        # An account brought to its business type: lead details, scripts, and the AI's
        # suggestion where nobody chose a type (D-722), from the outbox
        # (`admin/business_type.queue_apply`, migration d7a3c91e5b20).
        apply_business_type,
        # A standard field's improved wording onto agents still carrying the old one word
        # for word (D-881), from the outbox (migration b3d7e2a9c461).
        refresh_field_reason,
        # The trade plans' retired example lines off agents still carrying them word for
        # word (D-962), from the outbox (migration e962a4c1d7b3).
        strip_retired_example_lines,
        # Stored gaps and call mistakes read again after a check was narrowed (D-970),
        # from the outbox (migration a7d3e9c1f570, and again f5a9c3e1d7b2 for L5-05).
        recheck_call_quality,
        # One agent's step of the speech-habit fix (D-1089), from the outbox, queued per
        # agent and hour by the `heal_speech_habits` sweep.
        heal_agent_speech,
        # Notes from outbound calls filed under the person called, not the business's own
        # number (L5-02), from the outbox (migration f5a9c3e1d7b2).
        refile_caller_memories,
        # Test conversations against the agent and the auto-improve proposal that follows
        # a run with failures (D-724), from the outbox (`agents/test_conversations`).
        improve_agent_test_run,
        run_agent_test_conversations,
        # Pip's repair of the faulted lines of a line's or campaign's script, from the outbox
        # (`agents/script_heal`: a save, the healer's fix of a real call's mistake, the
        # hourly sweep), deferring itself to its debounce.
        repair_holder_script,
        draft_campaign_script,
        draft_line_script,
        # A draft tried on simulated callers before the owner reviews it (W3.4), from the
        # outbox (`script_sim_gate.queue_try`, queued by the draft job above).
        try_script_draft,
        # The company training Pip writes in the background, from the outbox
        # (`agents/company_training.schedule_write`), deferring itself to its debounce.
        draft_company_training,
        # An opening line written again to say the notices switched on in its own words
        # (D-971), from the outbox (`agents/opening_notices.queue_opening_notices`).
        weave_opening_notices,
        # The same for an Inbound line's or a campaign's own script when the account's
        # notice switches move (D-1021, `agents/opening_notices.queue_account_holder_notices`).
        weave_holder_opening_notices,
        # The outcome of each step that has none, written by Pip (D-1036), from the outbox
        # (`campaigns/step_outcomes.queue_after_save`), deferring itself to its debounce.
        write_step_outcomes,
        # A campaign's WhatsApp follow-up, written by Pip on the owner's press (D-1041,
        # `follow_ups/campaign_whatsapp.set_up`), from the outbox.
        write_campaign_whatsapp_follow_up,
        # The Improve tab's automatic moves for a campaign: a decided opening test, and the
        # best hours when Pip may (`campaigns/improve.queue_improve`, after its calls end).
        campaign_improve,
        # A notice switch migration f2477c8d623d turned back on, put onto the account's
        # calls as a flip is (D-1021, `publishing.queue_notices_reach_calls`).
        refresh_account_notices,
        # A campaign's or line's changed "What it notes" put on its calls after a change
        # that committed with no route to do it (`campaigns/notes_live.queue_put_live`).
        put_job_notes_live,
        # A campaign upload's landline check, from the outbox (`campaigns/line_types`).
        look_up_campaign_lines,
        # The teach box (founder decision 9) and saved test cases made from real calls
        # (founder decision 11), both from the outbox (`apps/api/teach/`).
        run_kb_teaching,
        # A guided question's grounded draft answer (D-893), from the outbox
        # (`teach/questions.list_questions`).
        draft_teach_question,
        name_gap_topics,
        # "Meet your agent" (D-855), from the outbox (`first_run/service.py`): a spoken piece
        # of the brief heard, its follow-up questions chosen, and the first agent's AI notice.
        hear_first_run_recording,
        write_first_run_questions,
        switch_on_first_notice,
        # An account's AI-written examples and suggestions (D-827), from the outbox
        # (`tenancy/business_copy.queue_generation` and `sweep_business_copies`).
        generate_business_copy,
        # The walk that rewrites copies behind a new prompt version, queued once at start.
        upgrade_business_copies,
        # One agent's AI draft of its call outcomes (D-836), from the outbox
        # (`agents/call_outcomes.queue_draft`).
        draft_business_outcomes,
        # Lead-detail suggestions from the business's script, facts and callers' unlisted
        # answers, and one agent's collect list rebuilt after its details changed (D-889),
        # both from the outbox (`agents/field_suggestions`).
        suggest_lead_details,
        rebuild_collect,
        # Whether one agent's callers follow along on their phone (founder, 5 Nov 2026),
        # from the outbox (`agents/caller_help`).
        judge_caller_help,
        # Pinned facts re-spliced into every agent (founder decision 9).
        recompile_pinned_facts,
        # The facts each agent knows by heart (D-1142), from the outbox
        # (`agents/hot_facts.request_recompute`) and the daily `sweep_hot_facts`.
        recompute_hot_facts,
        # Pip's detectors for one account (D-936), queued hourly by `sweep_pip_notes`.
        detect_pip_notes,
        # D-720. A saved setting brought onto every live agent it changes: the walk in
        # bounded batches and one agent's retry ladder, both from the outbox
        # (`agents/live_apply.queue_live_apply`).
        apply_live_settings,
        apply_live_agent,
        # D-1097. Every agent moved to the engine just selected, one at a time, one that could
        # not be moved asked for again, and what a moved agent left answering a number on its
        # old engine kept current. All from the outbox (`ops/engine_switch`,
        # `agents/engine_moves`).
        move_agents_to_engine,
        move_agent_to_engine,
        refresh_left_engine_agent,
        # An engine agent nothing of ours uses any more, deleted once no call needs it: owed by
        # a publish that recreated it, a holder or test copy given back, and an engine switch
        # (`agents/service.RETIRE_MOVED_AGENT_JOB`).
        retire_moved_engine_agent,
        # A stopped client's rented numbers held, resumed or released, and the owner told
        # (D-860), from the outbox (`campaigns/number_holds.queue_hold_settlement`).
        settle_number_holds,
        notify_number_hold,
        # What a client is asked to do next on the way to its new number (D-1117), from the outbox
        # (`campaigns/new_numbers.tell_client`).
        notify_new_number,
        # A paying, verified client's certificates sent to the phone company with nobody
        # pressing (D-1134), from the outbox (`campaigns/papers_by_itself.owe_papers`).
        send_number_papers,
        # Plivo's word that a client's application changed, queued by voice-runtime's
        # `plivo_papers`. Unregistered, that word would be lost and the quarter-hourly reading
        # alone would find the change.
        check_number_application_now,
        # A call's English, again: an owner's "Try again" from the outbox
        # (`crm/translation.request_translation`) or the backfill below.
        translate_call_job,
        run_post_call_pipeline,
        # D-902. A call's per-turn timings, queued by the post-call pipeline. Unregistered,
        # every call would show its split as not timed while the engine held it.
        fetch_call_timeline,
        # D-808. One call's recording copied again, queued by the missing-recording sweep
        # and by the operator's per-call action. Unregistered, both would report a re-copy
        # requested while nothing ran, until the platform deleted the only copy.
        recopy_call_recording,
        # D-1097. What a phone company said about a call of our own loop, queued by
        # voice-runtime's carrier callbacks. Unregistered, every call nobody answered
        # would wait for the sweep.
        settle_carrier_event,
        # A complaint the phone company forwarded, queued by voice-runtime's UCC callback.
        # Unregistered, the complainant would stay callable until the daily sweep.
        settle_carrier_complaint,
        # Plivo's own charge for one call, read from its call record after the call when the
        # hangup notice did not carry it (`workers/carrier_charges.on_call_over`).
        read_carrier_charge,
        # A warm hand-over nobody joined, ended (`engine/plivo_mpc`): queued at its deadline by
        # the api and when voice-runtime hears the person or the caller leave.
        settle_warm_hand_over,
        # D-841. One call's failed reading read again, queued by `sweep_failed_extractions`.
        reread_call_extraction,
        notify_hot_lead,
        # D-1048. A finished campaign's bell item and email, queued with its `completed`
        # write; and the alert settings' "Send me a sample".
        notify_campaign_finished,
        send_alert_sample,
        # D-1054. One phone alert (or the several quiet hours held, or a test) to each device
        # that should hear it; queued by the sweep below, the release sweep and the test button.
        send_push,
        # D-904. Tell my team: a caller's details to the business's verified team address
        # (from the post-call pipeline and the agent's in-call action), and the code that
        # verifies that address.
        deliver_team_alert,
        send_team_contact_code,
        # D-940. Follow-ups: one run moved on, and what a finished call means for them.
        drive_follow_up_run,
        follow_up_call_ended,
        # D-23: the client's CRM hears about leads and calls through the same outbox as
        # every other side effect, so a delivery cannot outlive a rolled-back write.
        deliver_outbound_webhook,
        # D-1049. The owner's notice that the breaker paused one of their destinations.
        notify_endpoint_paused,
        # A DPDP erasure is queued rather than run inline: it touches many rows and must
        # survive a request timing out halfway through.
        execute_deletion_request,
        # The other erasure: the end of an engagement rather than one data principal's
        # §12 request. Queued for the same reason and registered here for the reason the
        # WhatsApp pair below is — an unregistered job is not a dormant feature, it is a
        # row walking its retry ladder into the DLQ while the console reports the
        # offboarding as under way.
        execute_tenant_erasure,
        # Both WhatsApp jobs. An unregistered job is not a dormant feature — the outbox
        # publishes it, arq does not recognise the name, and the row walks its retry
        # ladder into the DLQ while every screen reports the message was queued.
        # `scripts/check_job_wiring.py` is the gate now (D-199) and it derives the
        # three-way agreement rather than reading a list; this pair is why it exists.
        notify_hot_lead_whatsapp,
        escalate_campaign_contact,
        # ACTIONS feature. The in-call/after-call action executor acks the caller fast and
        # queues the audit row here (hard rule 3 — no DB write on the tool path). An
        # unregistered name would DLQ every action's audit while the tool itself succeeded,
        # leaving invocations unlogged — the `check_job_wiring` shape.
        record_action_invocation,
        # D-700. A client's slow in-call write (a CRM record, a sheet row) that the agent
        # acknowledged on the call; unregistered, the caller would be told "noted" and
        # nothing would be written.
        run_client_action,
        # D-700. A finished call's after-call actions (a thank-you WhatsApp, a CRM record),
        # queued once per call by the post-call pipeline through the outbox.
        run_after_call_actions,
        # D-170. Every one-time secret `apps/api/authn` mints is delivered by this job, so
        # an unregistered one means a reset link that is promised, queued, DLQ'd and never
        # sent — while the sign-in screen truthfully reports that an email was on its way.
        deliver_auth_email,
        # D-432. The big red switch's recall arm. Fired on the halt EDGE by
        # `ops/routes.set_platform`, not cronned — an unregistered one means the switch
        # reports outbound stopped while every dial the vendor already accepted rings on,
        # which is the `check_job_wiring` shape 3 failure on the one control an operator
        # throws when something is going wrong.
        recall_queued_dials,
        # D-428(b), the recall's other arm and the one with a regulator behind it.
        # Published by the outbox in the same transaction as a `dnc_list` insert, so an
        # unregistered name here does not read as a dormant feature: arq accepts the
        # enqueue, the outbox row says `published`, `Worker.run_job` drops it with a
        # warning nothing reads — and the suppression is honoured for the next dispatch
        # tick while the dials already queued at the vendor ring anyway, with every screen
        # reporting the number suppressed.
        recall_dials_for_dnc,
        # THE EMPTY-WALLET WARNING (2 Sep 2026). Published by `billing.service.record_entry`
        # in the same transaction as the ledger entry that crossed the line, so an
        # unregistered name here is not a dormant feature: the outbox marks the row
        # `published`, arq drops the job with a warning nothing reads, and a client's
        # outgoing calls stop with no notice at all — which is precisely the founder's
        # stated failure ("a client whose phone stops being answered because a top-up
        # lapsed is a client who leaves"). `check_job_wiring` shape 3.
        notify_low_balance,
        # D-699. The client email for an auto-recharge or mandate event, published through
        # the outbox by `billing/auto_recharge`. `check_job_wiring` shape 3.
        send_payment_notice,
        # Also a daily cron; queued when Razorpay retries with a secret we have replaced.
        reconcile_razorpay,
        # D-685. THE "YOUR TRIAL HAS STARTED" EMAIL, published by `trial_routes.open_trial`
        # through the outbox in the trial row's transaction. Unregistered, the outbox marks
        # the row published and arq drops it: `check_job_wiring` shape 3.
        notify_trial_started,
        # The "your free test minutes are used" email, published through the outbox by
        # `workers/trials._end_if_minutes_used` when the minutes end a trial early.
        notify_trial_minutes_used,
        # D-840. The email before a purchase's credit lapses, promised through the outbox by
        # the daily `expire_credit_lots` sweep, once per lot.
        notify_credit_lapsing,
        # D-890. The client's notice and email and every super admin's alert after a grant
        # or a complimentary conversion, from the outbox (`billing/comp_notices`).
        notify_comp,
        # D-1055. A partner's referral reward, from the outbox, once the account it referred
        # first pays (`billing/referrals.owe_referral_reward`).
        credit_referral_reward,
        # D-1126. A paying client's own sub-account at the phone company, from the outbox, once
        # it first pays (`campaigns/carrier_accounts.owe_carrier_account`).
        create_carrier_account,
        # Every operator's email when a client asks for more calls at once, from the outbox
        # (`tenancy/call_line_requests.ask_for_more`).
        notify_call_lines_request,
        # The written erasure request to a voice platform that deletes no single call, from
        # the outbox the erasure job writes (`compliance/processor_erasure`).
        send_engine_erasure_request,
        # D-932. The client's email after a KYC review is decided, promised through the
        # outbox by `compliance/kyc_review.decide_kyc_review`.
        notify_kyc_decision,
        # D-547 EDITABLE RATE CARD. Enqueued through the OUTBOX in the same transaction as
        # the `platform_list_rates` card it announces, so an unregistered name here is the
        # `check_job_wiring` shape 3 failure with a PRICE behind it: the outbox marks the
        # row published, arq drops the job, and every prepaid client silently learns their
        # new per-minute rate from their first invoice under it. The fan-out reads the
        # client list; the child sends one notice.
        fan_out_rate_card_notice,
        notify_rate_card_change,
        # A key saved in the console, put in Bolna's account (D-1097).
        push_bolna_keys,
        # The call loop's secret, put in its Pipecat Cloud secret set and redeployed; published
        # by `ops/secret_routes` and the ops Pipecat Cloud panel.
        push_pipecat_cloud_secrets,
        # A copy of the call loop started for an owner who is typing their number into a test-call
        # form; published by `agents/trial_call_routes`.
        wake_call_loop,
        # An agent's opening made as sound (D-1145), from the outbox when the agent is saved
        # (`engine/pipecat`) and from a call that found none (`worker/voice_service`).
        make_opening_sound,
        # The agent that answers our test numbers on Bolna, after a save of its switch or of
        # a test number; published by `ops/config_service`.
        converge_bolna_trial_line,
        # D-551. THE CREDIT CUTOVER ON THE INBOUND LEG. Published by
        # `billing.service.record_entry` on BOTH crossings of zero, in the same transaction
        # as the ledger row that earned them, and by the post-call meter as its backstop.
        # An unregistered name here is the `check_job_wiring` shape 3 failure at its worst
        # in this list, because it fails in BOTH directions and neither is visible: the
        # outbox marks the row published, arq drops the job with a warning nothing reads,
        # and either a client with no credit goes on having calls answered that nobody is
        # paying for, or — the one that loses the client — a client who has just topped up
        # keeps hearing their own customers turned away, all night, with every screen
        # reporting their balance restored.
        apply_inbound_credit_state,
        # D-534. The upload lane's one job: read a client's document into text, approve it
        # if its submitter could, and publish it to the voice platform. Enqueued through
        # the OUTBOX in the same transaction as the `kb_uploads` row, so an unregistered
        # name here is the `check_job_wiring` shape 3 failure with a screen behind it — the
        # outbox marks the row published, arq drops the job with a warning nothing reads,
        # and the client watches an upload sit at "received" for ever while every one of
        # our screens reports it as queued.
        ingest_kb_source,
        # D-658. Publishes knowledge an account member typed, taught or confirmed from the
        # assistant; enqueued through the OUTBOX in the submission's transaction, so an
        # unregistered name here leaves the source "approved, not live" for ever.
        publish_kb_source,
        # A client's passages translated and embedded as soon as they are published, from the
        # outbox (`kb/service.request_index`).
        index_knowledge,
        # D-893 L8. Read one saved PDF or link again ("Read it again", the backfill script),
        # enqueued through the OUTBOX (`kb/reading.py`).
        read_kb_upload,
        # A removed upload's objects, deleted after the removal commits (`kb/uploads.py`).
        delete_kb_upload_objects,
        # D-538. Queued in the SAME transaction as the closure it announces, so a client
        # is never told about a closure that rolled back and a closure never commits with
        # nobody told. Registered here because an unregistered job name is a DLQ
        # generator — `tests/job_registration_test.py` is what makes that a failing test
        # rather than a silent one.
        notify_account_closed,
        notify_campaign_archived,
        # D-544. The client's three maintenance notices — the advance warning, the "we are
        # in it now" and the "it is over" — plus the amendment. Published by the
        # maintenance tick through the OUTBOX in the same transaction as the claim that
        # says the fan-out happened, so an unregistered name here is the `check_job_wiring`
        # shape 3 failure with a specific edge to it: the window's row would record every
        # notice as sent, arq would drop each job with a warning nothing reads, and the
        # first a client heard of a planned outage would be their dashboard refusing to
        # load. The whole point of a PLANNED window is that nobody is surprised by it.
        notify_maintenance,
    )
]

#: How long arq may keep a finished job's ARGUMENTS, for the jobs whose arguments are a
#: credential or personal data. arq writes a finished job's args into `arq:result:<id>` for
#: `keep_result` seconds (`arq.jobs.serialize_result`), and that key is also the job-id
#: dedupe after completion, so the window is chosen per job rather than cut for all:
#:
#: * `deliver_auth_email` keeps nothing. Its args are a live one-time credential (a reset
#:   token, an invitation or operator-setup link, an OTP) whose outbox copy is scrubbed at
#:   publish; an hour of result would be the whole life of a reset link. What is given up is
#:   a re-send of the same message to the same mailbox when a dispatch tick enqueues and dies
#:   before committing, the cheaper failure.
#: * The outbox jobs that carry a lead's details, a caller's numbers or a contact address
#:   keep `OUTBOX_RESULT_WINDOW_S`. Their only duplicate is that same dying tick: the row's
#:   claim lapses after `OUTBOX_CLAIM_LEASE` and the next tick re-enqueues it under the same
#:   job id, which the result key refuses while it lasts. So the window outlives the lease
#:   and a tick, and nothing else, instead of the worker-wide hour. It is the cheap first
#:   refusal, not the guarantee: a re-publish that outlasts it (the database down for
#:   longer) is skipped by `outbox_consumer.consume_outbox_once`, which reads the message's
#:   durable `consumed_at`.
#: * `run_post_call_pipeline` keeps nothing, for the dedupe rather than the args. Its id is
#:   the call, so a kept result swallowed every later run of that call for an hour: the
#:   `call.analysed` delivery that carried the transcript and the poller's re-drive were both
#:   dropped after a run on `call.completed` (D-848). Overlapping runs are still refused while
#:   one is queued or in flight; a finished one leaves the id free, and every stage is
#:   re-runnable (metering and the CRM fan-out are claimed once per call in the database).
#: * `ingest_engine_event` keeps nothing, for the same reason. Its ids are the delivery's
#:   event and the poller's `reconcile` key, so a kept result of a run that gave up (the
#:   engine not answering through its whole ladder) refused for an hour both the vendor's
#:   re-send of that event (`webhook_claimed_without_job`: claimed, never run) and every
#:   poller re-drive of the call, while the listing window moved past it. Duplicate
#:   deliveries are refused by the inbox claim, not by this id.
#: * `settle_carrier_event` keeps nothing, for the same reason. Its id is the carrier's call
#:   and what the callback says, and a run that gave up marks the inbox row failed, so the
#:   phone company's re-send is re-claimed and must be allowed to run. The carrier sweep
#:   settles a call whose callback never ran; it does not replay the callback.
OUTBOX_RESULT_WINDOW_S: Final[int] = int(
    (OUTBOX_CLAIM_LEASE + timedelta(minutes=3)).total_seconds()
)
RESULT_WINDOW_S: Final[Mapping[str, int]] = {
    deliver_auth_email.__name__: 0,
    # A live verification code, for `deliver_auth_email`'s reason.
    send_team_contact_code.__name__: 0,
    # Carries the agent's note of the caller's problem.
    deliver_team_alert.__name__: OUTBOX_RESULT_WINDOW_S,
    run_post_call_pipeline.__name__: 0,
    ingest_engine_event.__name__: 0,
    settle_carrier_event.__name__: 0,
    # For `settle_carrier_event`'s reason: a run that gave up marks the inbox row failed, and
    # the carrier's re-send must be allowed to run.
    settle_carrier_complaint.__name__: 0,
    deliver_outbound_webhook.__name__: OUTBOX_RESULT_WINDOW_S,
    recall_dials_for_dnc.__name__: OUTBOX_RESULT_WINDOW_S,
    notify_account_closed.__name__: OUTBOX_RESULT_WINDOW_S,
    notify_campaign_archived.__name__: OUTBOX_RESULT_WINDOW_S,
    notify_endpoint_paused.__name__: OUTBOX_RESULT_WINDOW_S,
}


def _with_result_window(job: Any, seconds: int) -> Function:
    """`job` as an arq `Function` with its own `keep_result`, still answering to its name.

    A per-job `keep_result` exists only on arq's `Function`, which carries `.name` but not
    the `__name__`/`__qualname__` every other entry here has and every reader of this list
    keys on (`check_job_wiring`, the registration tests). `Function` is a plain dataclass,
    so the two names go on the instance rather than into a second registry shape.
    """
    registered = func(job, keep_result=seconds)
    vars(registered).update(__name__=job.__name__, __qualname__=job.__qualname__)
    return registered


_unwindowed = set(RESULT_WINDOW_S) - {getattr(fn, "__name__", "") for fn in FUNCTIONS}
if _unwindowed:
    raise RuntimeError(f"result windows name jobs that are not registered: {sorted(_unwindowed)}")
FUNCTIONS = [
    _with_result_window(fn, RESULT_WINDOW_S[fn.__name__])
    if getattr(fn, "__name__", "") in RESULT_WINDOW_S
    else fn
    for fn in FUNCTIONS
]

_unregistered_bulk = BULK_JOBS - {getattr(fn, "__name__", "") for fn in FUNCTIONS}
if _unregistered_bulk:
    # A name routed to the bulk queue that no worker answers to would be dropped there
    # with arq's "function not found" warning; refuse to boot instead.
    raise RuntimeError(
        f"BULK_JOBS names jobs that are not registered: {sorted(_unregistered_bulk)}"
    )
#: What `BulkWorkerSettings` registers: the same objects as `FUNCTIONS`, filtered.
#:
#: `FUNCTIONS` keeps every bulk job as well, and that is permanent rather than a rollout
#: step: a producer still on a pre-D-929 image (the old api during a deploy's swap, or a
#: rollback) enqueues bulk jobs on the default queue, and a main worker that did not
#: answer to them would drop each one with arq's "function not found".
BULK_FUNCTIONS = [fn for fn in FUNCTIONS if getattr(fn, "__name__", "") in BULK_JOBS]

#: What each registered cron costs per tick, keyed by the arq job name.
#:
#: Written by `_cron` and by nothing else, so it cannot fall behind `CRON_JOBS`:
#: `tests/job_registration_test.py` derives the fleet-wide set from this and asserts every
#: registered job appears, which is what stops a new fan-out from quietly skipping the
#: collision guard. `fleet_walk.WalkShape` carries the argument for why the CLASSIFICATION
#: is declared rather than derived, including the three derivable signals that were
#: measured against this tree and found insufficient.
WALK_SHAPES: dict[str, WalkShape] = {}


#: The zone every cron field below is written in: IST (D-709), handed to arq as
#: `WorkerSettings.timezone`. arq otherwise evaluates cron fields in the HOST's zone
#: (`Worker.__init__`: `datetime.now().astimezone().tzinfo`, arq 0.28.0), so the same
#: `hour={8}` would fire at different instants on a UTC container and an IST one, and the
#: `TZ` the image sets would quietly move every job.
#:
#: The move from the host's UTC was made by adding five to every `hour` and leaving every
#: minute alone, so every job fires 30 minutes EARLIER than before in absolute time and
#: keeps its order and spacing against every other job (the fleet-walk collision guard in
#: `tests/job_registration_test.py` compares the same fields it always did). Minute-only
#: crons keep their numbers, which now count from the IST hour. The before/after table is
#: D-709 in docs/ROADMAP.md.
CRON_TIMEZONE: Final = IST


def _cron(coroutine: Any, *, walk: WalkShape, **kwargs: Any) -> CronJob:
    """`arq.cron`, plus the one fact its schedule cannot be read without.

    `walk` is keyword-only and has NO default on purpose. A fleet-wide fan-out that shares
    a firing minute with another one competes for the worker and the pool, and a walk
    under a `WalkBudget` that loses that race latches `exhausted` and starves the same
    deterministic tail every tick — so `trial_sweep_truncated` fires nightly on a healthy
    fleet and stops being read. The set that guard runs over used to be hand-written in
    the test file and checked in one direction only; four collisions accumulated behind
    that hole in the months after it was written. Registering without declaring a shape is
    now a `TypeError` at import.
    """
    job = cron(alert_unreported_failure(coroutine), **kwargs)
    WALK_SHAPES[job.name] = walk
    return job


# Crons are traced too. They have no enqueuing parent, so each tick is its own ROOT
# trace — which is the point for `dispatch_outbox`: outbox lag is a stage of the same
# 2-minute SLO, and it is invisible from the call's own trace.
CRON_JOBS = [
    # The outbox dispatcher is the heartbeat of every reliable side effect.
    _cron(
        traced_job(dispatch_outbox),
        walk=bounded("one untenanted session, one bounded batch of outbox rows"),
        second={0, 10, 20, 30, 40, 50},
        run_at_startup=True,
    ),
    # The outbound webhook retry schedule's clock: a delivery waiting as a `retrying` row
    # is re-enqueued once its `next_attempt_at` passes. Every ten seconds because the
    # first wait is five; offset from the outbox tick it feeds the same queue as.
    # `max_tries` explicit (`cron()` defaults it to 1): the claim rolls back with a failed
    # enqueue, so a retried tick picks the same rows up again and nothing is lost.
    _cron(
        traced_job(retry_outbound_deliveries),
        walk=bounded("one untenanted UPDATE claiming at most RETRY_SWEEP_BATCH due rows"),
        second={5, 15, 25, 35, 45, 55},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE MAINTENANCE WINDOW'S ONLY ACTUATOR (D-544). Every fifteen seconds, because the
    # cadence IS the resolution of three promises a client and an operator both feel: how
    # soon after the window opens the platform stops accepting new work, how soon after the
    # last call ends it goes fully active, and how soon after it closes the portal comes
    # back. On the overwhelming majority of ticks it is one indexed read of a one-row table
    # and a return; the fleet walks only run while a window is open.
    #
    # `run_at_startup` because a worker that restarted mid-window must not leave the window
    # frozen for up to fifteen seconds in a state it has already outgrown — and because the
    # tick is the only thing that ends one.
    #
    # `max_tries` EXPLICIT for its neighbours' reason: `cron()` defaults it to 1 and
    # `WorkerSettings.max_tries` does not reach a function carrying its own. Retrying is
    # safe and is the point — every transition inside is a compare-and-swap, so a retried
    # tick that finds the work already done does nothing and says so.
    _cron(
        traced_job(maintenance_tick),
        walk=every_tick(
            "one untenanted read per tick, then one tenant_session per tenant to notify, "
            "under its own WalkBudget"
        ),
        second=set(MAINTENANCE_TICK_SECONDS),
        run_at_startup=True,
        max_tries=WORKER_MAX_TRIES,
    ),
    # A7-16: the admin client-health board, computed here rather than per console poll.
    # `run_at_startup` so a restarted worker serves a fresh board at once.
    _cron(
        traced_job(refresh_client_health),
        walk=every_tick(
            "one admin read of the directory, then one tenant_session per live account, "
            "kept in Redis for the console"
        ),
        minute=set(range(0, 60, CLIENT_HEALTH_REFRESH_S // 60)),
        second={25},
        run_at_startup=True,
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-31: the guarantee of record, not a safety net. 10 minutes matches the window
    # in which a Bolna execution reaches `completed` plus margin.
    #
    # `max_tries` EXPLICIT, for its neighbours' reason and with the sharpest version of
    # it (R-4): `cron()` defaults `max_tries` to 1 and `WorkerSettings.max_tries` does not
    # reach a function carrying its own, so this job — the ONLY mechanism that recovers a
    # webhook Bolna never delivered — was finished on its first attempt by any error the
    # tick met, including a container swap cancelling it mid-sweep. The sweep itself now
    # isolates per execution, so what reaches this ladder is the tick-wide failure (the
    # engine listing, Redis, the pool) rather than one tenant's, and re-running it is free:
    # every re-drive is enqueued under a fixed `job_id_for(..., "reconcile")`, so a retried
    # tick cannot double-drive an execution the previous attempt already queued.
    _cron(
        traced_job(reconcile_executions),
        walk=bounded("one vendor listing, then one session per execution in it"),
        minute={0, 10, 20, 30, 40, 50},
        run_at_startup=True,
        max_tries=WORKER_MAX_TRIES,
    ),
    # `max_tries` here too, though this one DOES self-heal on its next tick 30 minutes
    # later: the alarm's whole job is to notice that the pipeline is late, and an alarm
    # that gives up on its first transient database error is silent for exactly as long
    # as the incident it exists to report. Half an hour of that is not free.
    _cron(
        traced_job(report_stalled_pipeline),
        walk=fleet_wide("one tenant_session per callable tenant"),
        minute={5, 35},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-1097. Calls of our own loop whose ending nobody reported, asked of the phone
    # company, and the nightly clearing of what their rows hold about a person.
    _cron(
        traced_job(sweep_voice_calls),
        walk=bounded("one scan function over open calls, capped, plus a read per due call"),
        minute=VOICE_CALL_SWEEP_MINUTES,
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(watch_voice_loop),
        walk=bounded("one existence check and one HTTP reading, taken twice when it is bad"),
        minute=VOICE_LOOP_WATCH_MINUTES,
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(read_voice_loop),
        walk=bounded("one existence check and one HTTP reading, taken twice when it is down"),
        second=VOICE_LOOP_READ_SECONDS,
    ),
    # D-1140. What the loop's own server last said of its disk, processor and certificate.
    _cron(
        traced_job(watch_voice_server),
        walk=bounded("one read of Redis"),
        minute=VOICE_SERVER_WATCH_MINUTES,
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(healer_sweep(watch_own_call_service)),
        walk=bounded("a few platform reads, one loop reading, and a key probe while one fails"),
        minute=OWN_CALL_SERVICE_MINUTES,
        max_tries=WORKER_MAX_TRIES,
    ),
    # Reads of our Plivo account (`workers/plivo_reads`): a recording Plivo holds is a caller's
    # voice behind a public link, and its published prices check the attested ones. Daily,
    # because neither changes faster and each read is one or a few requests.
    _cron(
        traced_job(sweep_carrier_recordings),
        walk=bounded("at most MOST_PAGES pages of one Plivo listing"),
        hour={6},
        minute={41},
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(check_carrier_prices),
        walk=bounded("one Plivo read, one Redis write and two attestation reads"),
        hour={6},
        minute={47},
        max_tries=WORKER_MAX_TRIES,
    ),
    # Complaints the phone company registered, read once a day in case a callback was lost; and
    # every hour, the ones whose proof is nearly due (`workers/carrier_complaints`).
    _cron(
        traced_job(sweep_carrier_complaints),
        walk=bounded("one paged carrier listing, then one tenant_session per complaint found"),
        hour={COMPLAINT_SWEEP_HOUR},
        minute={COMPLAINT_SWEEP_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(check_complaint_deadlines),
        walk=bounded("one untenanted read of complaints, a tenant_session per one nearly due"),
        minute={COMPLAINT_DEADLINE_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # Plivo's signing token for voice-runtime, which checks every Plivo request with it.
    _cron(
        traced_job(keep_carrier_signing),
        walk=bounded("one Redis read and one Redis write"),
        second=CARRIER_SIGNING_SECONDS,
        run_at_startup=True,
        max_tries=WORKER_MAX_TRIES,
    ),
    # Our Plivo balance, which an India account cannot top up by itself and which stops every
    # call at nothing; alarmed below the console's two figures and when it cannot be read.
    _cron(
        traced_job(watch_carrier_balance),
        walk=bounded("one vendor GET and one Redis write"),
        minute=CARRIER_BALANCE_MINUTES,
        second={CARRIER_BALANCE_SECOND},
        max_tries=WORKER_MAX_TRIES,
    ),
    # Yesterday's charges from Plivo against our attested line price, once each morning IST.
    _cron(
        traced_job(check_carrier_charges),
        walk=bounded(
            "one Redis hash of a day's calls and one price read, more only on a day "
            "the line price changed"
        ),
        hour={CARRIER_CHARGE_HOUR},
        minute={CARRIER_CHARGE_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(prune_voice_calls),
        walk=bounded("one scan function over settled calls, capped per batch"),
        hour={VOICE_CALL_PRUNE_HOUR},
        minute={VOICE_CALL_PRUNE_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # Plivo's live calls, queued dials and yesterday's call records against ours: an orphan call
    # holds one of the account's calls at once and is charged; a late queued dial can ring
    # outside the calling window or a person on the do-not-call list.
    _cron(
        traced_job(sweep_plivo_live_calls),
        walk=bounded("one vendor listing, then a read per live call no open call of ours names"),
        minute=PLIVO_LIVE_SWEEP_MINUTES,
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(sweep_plivo_queued_calls),
        walk=bounded("one vendor listing, usually empty, then a read per queued dial"),
        second={PLIVO_QUEUED_SWEEP_SECOND},
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(reconcile_plivo_calls),
        walk=bounded("one scan function over a day's calls, then vendor pages under a budget"),
        hour=set(PLIVO_RECONCILE_HOURS),
        minute={PLIVO_RECONCILE_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE COPILOT'S SEMANTIC DISTILLATION (migration d4a9c17e6b02). Daily at 03:25 IST
    # (D-982): one model call per person a day, at an hour no other fleet-wide walk fires
    # (the daily ones start at 04:00, and :25 is no hourly walk's minute).
    #
    # A CRON AND NOT AN ENQUEUE, deliberately: an enqueue per copilot turn would be a paid
    # model call per turn, which is the cost this whole job exists to keep OFF the live
    # path. `copilot_memory.MAX_PEOPLE_PER_RUN` is therefore the most calls this feature
    # can make in a day, and the cadence IS the spend rate.
    #
    # `max_tries` EXPLICIT for its neighbours' reason — `cron()` defaults it to 1 and
    # `WorkerSettings.max_tries` does not reach a function carrying its own. Retrying is
    # safe: the job is idempotent on `copilot_memories.distilled_at`, stamped in the same
    # transaction as the rows it produced, so a re-run finds nothing rather than paying
    # twice for the same conversation.
    _cron(
        traced_job(distil_copilot_memories),
        walk=fleet_wide("one tenant_session per tenant with a worklist row, plus a model call"),
        hour={DISTILL_HOUR},
        minute={DISTILL_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE COPILOT CONVERSATION ENDING WITH ITS OWNER'S LAST SESSION (D-540, migration
    # c7e0b2a94f13). Hourly at :17, clear of the poller (:00/:10/...), the stall report
    # (:05/:35) and reconciliation (:15/:45).
    #
    # A CRON AND NOT AN ENQUEUE for a different reason from its neighbour above: there is
    # nothing to enqueue FROM. A session ends because a timestamp passed — no request runs,
    # no row is written, nothing fires — so an event-driven design here would be correct
    # for sign-out and silently wrong for the case that actually happens most, which is a
    # closed tab. `copilot/transcript.py` observes the same fact lazily on the person's
    # next request; this is what observes it for the person who never makes one.
    #
    # HOURLY IS THE RESOLUTION OF THE PROMISE, and it is bounded on both sides: a person
    # who returns inside the hour has their dead thread cleared by the lazy check before
    # they see a word of it, so the only thing this cadence decides is how long a
    # conversation nobody is reading stays on disk.
    #
    # NO MODEL CALL AND NO SPEND: two credential reads and one statement per tenant.
    # `max_tries` explicit for its neighbours' reason, and retrying is safe because the
    # job is a set of DELETEs whose predicate is re-derived from live state each time.
    _cron(
        traced_job(sweep_ended_conversations),
        walk=fleet_wide("one tenant_session per tenant with a worklist row"),
        minute={TRANSCRIPT_SWEEP_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE ASSISTANT'S ROUTINES (D-694, migration d3a7f5c19e42). Every minute, because the
    # minute IS the resolution of the schedule a person picked ("weekdays at 9:00"), at :30s
    # so it never shares a second with the :00 crowd. BOUNDED rather than a fleet walk: one
    # untenanted indexed read of what is due, then at most `MAX_FIRES_PER_TICK` short tenant
    # sessions. `max_tries` explicit for its neighbours' reason; retrying is safe because a
    # fire locks the routine `SKIP LOCKED` and claims its slot under a unique key.
    _cron(
        traced_job(fire_due_routines),
        walk=bounded(
            "one untenanted read of due routines, then one tenant_session per due routine, "
            "at most MAX_FIRES_PER_TICK"
        ),
        second={30},
        max_tries=WORKER_MAX_TRIES,
    ),
    # A Pip plan (D-893) whose worker stopped holding it is queued again. Every five minutes
    # at :40s: a stalled plan is one with no progress for ten. Resuming is safe because each
    # target is settled by a compare-and-set on `pending`.
    _cron(
        traced_job(resume_copilot_plans),
        walk=bounded(
            "one untenanted read of stalled plans, then one tenant_session per plan, "
            "at most MAX_RESUMES_PER_TICK"
        ),
        minute=set(range(2, 60, 5)),
        second={40},
        max_tries=WORKER_MAX_TRIES,
    ),
    # Pip jobs and teachings a `job_timeout` overrun left in flight, ended as failed with a
    # sentence (`interrupted_work.py` argues failing over re-queuing). Retrying is safe:
    # each statement only moves rows still past the cutoff.
    _cron(
        traced_job(end_interrupted_work),
        walk=bounded(
            "one untenanted outbox read for recent tenants, then one tenant_session each, "
            "at most MAX_TENANTS_PER_TICK"
        ),
        minute=set(INTERRUPTED_SWEEP_MINUTES),
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE OTHER HALF OF THE GUARANTEE (D-242). `reconcile_executions` above can only see
    # what `list_executions` returns, and that listing is filtered on when an execution
    # was CREATED — so a call that runs longer than the 30-minute window has fallen out of
    # it before its terminal transition ever happens, and one webhook lost past whatever
    # unbounded retry the vendor makes of it (`api-reference/limits.md:61`) left it
    # unrecoverable. This asks the engine directly about every call row still
    # non-terminal past the stall window.
    #
    # HALF-HOURLY, AND OFFSET. It is O(tenants) — `calls` is FORCE-RLS'd, so the question
    # can only be asked one tenant session at a time — which is why it is not a second
    # phase of the 10-minute tick: the common case (a short call whose webhook was lost)
    # is already covered there within ten minutes, and this population has been unfinished
    # for longer than the stall window by definition. :15/:45 keeps it clear of the poller
    # (:00/:10/...) and of `report_stalled_pipeline` (:05/:35), so the three fleet-wide
    # fan-outs never run in the same minute.
    #
    # `max_tries` EXPLICIT for its neighbours' reason: `cron()` defaults it to 1 and
    # `WorkerSettings.max_tries` does not reach a function carrying its own, so a sweep
    # that met one transient database error would be finished for the half hour.
    _cron(
        traced_job(reconcile_outstanding_calls),
        walk=fleet_wide("one tenant_session per callable tenant, plus vendor reads"),
        minute={15, 45},
        max_tries=WORKER_MAX_TRIES,
    ),
    # Connected calls whose recording we never copied, alarmed with the days left before
    # the voice platform deletes its copy (D-805). Hourly: the nearest deadline it reports
    # is measured in days, so an hour of latency costs nothing. `max_tries` explicit for
    # its neighbours' reason.
    _cron(
        traced_job(report_missing_recordings),
        walk=fleet_wide("one tenant_session per callable tenant"),
        minute={RECORDING_WATCH_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # Completed calls whose reading failed at the provider, re-read within a day (D-841).
    # Every 30 minutes, the spacing it keeps between two tries of one call.
    _cron(
        traced_job(sweep_failed_extractions),
        walk=fleet_wide("one tenant_session per callable tenant"),
        minute=set(REREAD_SWEEP_MINUTES),
        max_tries=WORKER_MAX_TRIES,
    ),
    # Forwarded lines (D-746): a line that normally brings calls and has been silent three
    # days opens one quiet episode (client notice and an attention alarm), and a test whose
    # settle job was lost is settled. Hourly, on a minute no other walk uses.
    _cron(
        traced_job(sweep_forwarded_lines),
        walk=fleet_wide("one directory read, then one tenant session per account"),
        minute={FORWARDING_SWEEP_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # The DPDP §12 equivalent of the line above, and the reason it exists is that there
    # WAS no equivalent: an erasure request whose job was lost to a deploy sat open
    # forever with nothing watching (P6.5). Hourly rather than half-hourly because
    # `ERASURE_OVERDUE_AFTER` is an hour — a tighter cadence would re-report the same
    # request without shortening the time to notice it.
    #
    # `max_tries` for its neighbour's reason, and more sharply: unlike the pipeline
    # stall, this walk is the only thing that re-queues a failed `execute_deletion_request`
    # (enqueued once, in the request's own transaction), so the walk going quiet on a
    # transient database error stops the recovery as well as the alarm.
    #
    # THE MINUTE COMES FROM THE MODULE (`ERASURE_PROBE_MINUTE`): this walk has a wall-clock
    # budget that a neighbour competing for the pool spends on waiting.
    # `dispatcher.ERASURE_PROBE_MINUTE` carries the argument and
    # `tests/job_registration_test.py` is the guard that keeps it true.
    _cron(
        traced_job(report_overdue_erasures),
        walk=fleet_wide("one tenant_session per ORGANIZATION, under a time budget"),
        minute={ERASURE_PROBE_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE FIVE-MINUTE FX PULL. The rate every dollar of vendor cost is converted at, kept
    # current without a restart (`apps/workers/fx_pull.py` argues the source, the cadence
    # and the failure ladder). Registered from the job's own `PULL_MINUTES` so the schedule
    # and its argument cannot drift.
    #
    # `run_at_startup` is deliberately NOT set. The rate is not needed to boot — a process
    # with no published rate converts at the configured fallback, which is what it did
    # before this job existed — and a deploy of N workers would otherwise fire N
    # simultaneous requests at a third party for one number none of them urgently needs.
    #
    # `max_tries` EXPLICIT for the reason its neighbours give: `cron()` defaults it to 1
    # and `WorkerSettings.max_tries` does not reach a function carrying its own. A pull
    # that gave up on its first transient failure would be silent for five minutes, which
    # is survivable — but the ladder is also what makes the LAST attempt's `alert()`
    # reachable, and that alert is the only dead-letter this queue has.
    _cron(
        traced_job(pull_fx_rate),
        walk=bounded("one HTTP request for one number"),
        minute=set(PULL_MINUTES),
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE VOICE CATALOGUE, HOURLY (D-585). The list of voices a client may pick from is
    # the ENGINE ACCOUNT's, not ours — our compiled list came from the model vendor's SDK
    # and the engine's provider offers a different subset, which surfaced as a 400 on a
    # live publish. This is the clock that keeps the cache honest; the founder cloning a
    # voice and wanting it NOW is served by `POST /v1/ops/voices/refresh` instead.
    #
    # `run_at_startup` deliberately NOT set, for `pull_fx_rate`'s reason: a deploy of N
    # workers would fire N simultaneous vendor requests for one list none of them urgently
    # needs, and a process with no cached rows offers no voices at all (D-588).
    #
    # `max_tries` EXPLICIT for its neighbours' reason: `cron()` defaults it to 1 and
    # `WorkerSettings.max_tries` does not reach a function carrying its own — and the
    # ladder is what makes the LAST attempt's `alert()` reachable.
    _cron(
        traced_job(refresh_voice_catalogue),
        walk=bounded("one untenanted session and one vendor listing for the whole fleet"),
        minute={REFRESH_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # The dispatch tick (FLOWS §5). Hard rule 5's DNC propagation deadline is
    # 'before the next dispatch tick' — this cron IS that tick.
    #
    # `second` comes FROM the dispatcher rather than being written here, because the
    # dispatcher now reasons about its own interval: it alerts when a tick overruns it
    # and it holds a lease sized against it. Two places writing "30" is how those stop
    # being true.
    #
    # **This schedule does NOT serialise the tick, and arq offers no setting that does.**
    # A cron job's arq id embeds its intended execution time (`arq/worker.py::run_cron`),
    # so the :30 tick and the :00 tick are different jobs with different in-progress keys
    # and will happily run at once; the documented alternative, a fixed
    # `cron(job_id=...)`, holds its in-progress key for 60s after the job ENDS
    # (`keep_cronjob_progress`) and would turn a 30-second tick into a 60-second one.
    # `campaign_dispatch._tick_lease` is where single-flight actually comes from.
    _cron(
        traced_job(dispatch_campaign_tick),
        walk=every_tick("one tenant_session per tenant holding an outbound line"),
        second=set(TICK_SECONDS),
    ),
    # D-940: Follow-up runs that fell due, dates that came, and (every tenth minute) runs
    # past their `max_days`. Every minute, because a wait or a step is promised to the
    # minute. A failed tick is retried; every move inside is a compare-and-swap.
    _cron(
        traced_job(follow_up_tick),
        walk=bounded(
            "one admin read (`follow_up_scan`, an in-database loop), then one tenant_session "
            "per account with work, at most `follow_ups.TENANTS_PER_TICK`, resuming after "
            "the last one handled"
        ),
        second={FOLLOW_UP_TICK_SECOND},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-1036: the outcome of each step no save has given one, Pip's to write (scripts saved
    # before outcomes were Pip's, a pass that died, an account that since turned Pip on).
    # Hourly; `step_outcomes.HOLDERS_PER_TICK` is the most model calls it starts in an hour.
    # Retrying is safe: queueing a pass already queued is a no-op (`agents/agent_pass`).
    _cron(
        traced_job(sweep_step_outcomes),
        walk=bounded(
            "one admin read (`step_outcome_scan`, an in-database loop), then one "
            "tenant_session per account with work, at most `HOLDERS_PER_TICK` holders, "
            "resuming after the last one reached"
        ),
        minute={STEP_OUTCOMES_SWEEP_MINUTE},
        second={15},
        max_tries=WORKER_MAX_TRIES,
    ),
    # `max_tries` for `apply_retention`'s reason, and it is the same class of job: the
    # other half of the retention obligation, on the same nightly cadence, with the same
    # "gone until tomorrow" failure mode and no next tick to self-heal on.
    _cron(
        traced_job(sweep_expired),
        walk=bounded("one untenanted DELETE over an expiry index"),
        hour={8},
        minute={17},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE RECURRING COST OF A PHONE NUMBER (D-537), and the only cost in this system that
    # no event produces: the vendor debits its wallet on a renewal date we do not observe
    # and issues nothing, so the only way a monthly rental enters the ledger is that we go
    # and write it. It writes the current IST billing month, and `record_number_rental` is
    # idempotent in the database on `number_rental:<number_id>:<YYYY-MM>`.
    #
    # DAILY, not only on the 1st: arq never runs a cron tick it missed, so a worker that
    # was down or mid-deploy at 07:28 on the 1st lost the whole month's number costs with
    # nothing to say so. Every later day of the month is a replay (one conflicting insert
    # per number) on the good path and the catch-up on the bad one.
    #
    # `max_tries` EXPLICIT for its neighbours' reason: `cron()` defaults it to 1 and
    # `WorkerSettings.max_tries` does not reach a function carrying its own.
    _cron(
        traced_job(meter_number_rentals),
        walk=fleet_wide(
            "one tenant_session per organization, then one usage event per bought number"
        ),
        hour={7},
        # :28, not :20: `draw_qa_samples` walks every organization on Monday 07:20, and a
        # 1st that falls on a Monday put two fleet walks in one minute twelve times a year
        # — the shape of collision a hand-checked list never catches.
        minute={28},
        max_tries=WORKER_MAX_TRIES,
    ),
    # The other half: a number bought at the vendor whose row never landed here is
    # invisible to the meter above and renews every month for nobody. Daily, because the
    # window between "the purchase succeeded and the INSERT did not" and somebody noticing
    # should be measured in hours, and one small GET is not a load. Read-only; it alarms
    # and changes nothing, deliberately (see the job).
    _cron(
        traced_job(healer_sweep(reconcile_engine_numbers)),
        walk=bounded("one vendor listing against one read per tenant"),
        hour={7},
        minute={35},
        max_tries=WORKER_MAX_TRIES,
    ),
    # Our Plivo account: client numbers on our application and labelled, no stray
    # applications. Daily; it repairs only what our own code made (see the job).
    _cron(
        traced_job(healer_sweep(sweep_plivo_account)),
        walk=bounded("two vendor listings against one read per tenant"),
        hour={7},
        minute={38},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-710. An account whose setup was finished by a path that did not move it, or before
    # the move existed, leaves `onboarding` within the hour.
    _cron(
        traced_job(complete_finished_onboardings),
        walk=bounded("one directory read, then one tenant session per account in onboarding"),
        minute={ONBOARDING_SWEEP_MINUTE},
        second={ONBOARDING_SWEEP_SECOND},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-720. Any live-apply run that stopped moving (a restarted worker, a lost
    # continuation, a maintenance window) is walked again from its cursor.
    _cron(
        traced_job(resume_live_apply),
        walk=bounded("one read of at most 50 open runs, one enqueue each"),
        minute=set(range(3, 60, 5)),
        second={50},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-1097. An engine switch that stopped moving is put back on the queue, and what moved
    # agents left on another engine is cleared up once nothing answers there.
    _cron(
        traced_job(resume_engine_switch),
        walk=bounded("one read of the open run, one enqueue"),
        minute=set(range(4, 60, 5)),
        second={20},
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(settle_left_engine_agents),
        walk=bounded("one read of at most 100 routes, one enqueue each"),
        minute={37},
        second={40},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-1003. A campaign's engine agent it no longer needs is retired, and an agent a campaign
    # put its script on before D-1003 gets its own back once that campaign has its own.
    _cron(
        traced_job(sweep_campaign_engine_agents),
        walk=bounded(
            "one directory read, then two tenant sessions per account with a campaign "
            "engine agent, under its own WalkBudget"
        ),
        minute={49},
        second={40},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-1019. Each agent's own engine agent given to the line or campaign that uses it, or
    # retired; only while the console's `agent_engine_retirement_sweep` is on (default off).
    _cron(
        traced_job(sweep_agent_engine_retirement),
        walk=bounded(
            "one directory read, then per account with an engine agent routed at most "
            "MAX_AGENTS_PER_RUN agents, under its own WalkBudget"
        ),
        minute={51},
        second={25},
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(measure_own_model_prompts),
        walk=fleet_wide("one tenant_session per organization, one prompt per live agent"),
        minute={PROMPT_MEASURE_MINUTE},
        second={20},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-1097. Our keys in Bolna's account, verified and put back; nothing without a Bolna key.
    _cron(
        traced_job(check_bolna_keys),
        walk=bounded("one vendor GET, and two requests for each key that is not ours"),
        minute={47},
        second={50},
        max_tries=WORKER_MAX_TRIES,
    ),
    # The agent on our test numbers on Bolna, as the console says; nothing without a Bolna key.
    _cron(
        traced_job(check_bolna_trial_line),
        walk=bounded("two vendor GETs, and one write per test number or agent out of place"),
        minute={53},
        second={20},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE CLIENT'S HALF (D-665): debit each client-priced number's current rental period.
    # Daily so a missed tick costs a day, not a month; which period is due is computed in
    # IST from the number's own anchor, never from this host-local schedule. :46 shares
    # its minute with no other fleet walk.
    # A STOPPED CLIENT'S RENTED NUMBERS (D-860): hourly, because a held number must be
    # released inside the day before its renewal (`number_holds.RELEASE_MARGIN`) and each
    # tick is a retry of the last. Each step is a CAS, so a tick meeting an outbox pass on
    # the same tenant does nothing twice.
    _cron(
        traced_job(sweep_number_holds),
        walk=fleet_wide("one tenant_session per organization, plus vendor calls per hold"),
        minute={NUMBER_HOLD_SWEEP_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(renew_number_rentals),
        walk=fleet_wide("one tenant_session per organization, then one per client-priced number"),
        hour={7},
        minute={46},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE OWNER'S DAILY SUMMARY (D-944): once a day in the evening, IST. Each account's day
    # is claimed before sending, so the retry this job raises re-walks the list and reaches
    # only the accounts left undelivered.
    _cron(
        traced_job(send_owner_digests),
        walk=fleet_wide("one directory read, then one tenant_session per opted-in organization"),
        hour={OWNER_DIGEST_HOUR},
        minute={OWNER_DIGEST_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # The same summary for the accounts that chose the morning (D-1048): yesterday, at 08:02.
    _cron(
        traced_job(send_morning_digests),
        walk=fleet_wide("one directory read, then one tenant_session per opted-in organization"),
        hour={OWNER_DIGEST_MORNING_HOUR},
        minute={OWNER_DIGEST_MORNING_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # ALERTS THAT WAITED (D-1048): what quiet hours held or the daily cap folded goes out as one
    # message once due. Every five minutes, so quiet hours end within five minutes of the hour.
    # Bounded: at most RELEASE_TENANTS_PER_TICK accounts a tick, starting after the last one
    # a previous tick reached (`fleet_walk.rotating_page`).
    # PHONE ALERTS (D-1054): every minute at :45s, the new hot leads, failed calls, low credit
    # and silent lines of each account holding a phone subscription go to the alert gate and,
    # when it says send, to `send_push`. Keyed per item, so a doubled tick queues nothing twice.
    _cron(
        traced_job(sweep_phone_alerts),
        walk=bounded(
            "one scan of accounts holding a phone subscription, then one tenant_session per "
            "account, at most PUSH_TENANTS_PER_TICK"
        ),
        second={45},
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(release_held_alerts),
        walk=bounded("one directory read of accounts with due alerts, capped per tick"),
        minute=set(range(1, 60, 5)),
        max_tries=WORKER_MAX_TRIES,
    ),
    # PACK CREDIT PAST ITS EXPIRY (D-840): hourly at :11 (founder, 10 Nov 2026), keyed per
    # lot. The debit draws every open lot without filtering on `expires_at`, so a lapsed lot
    # stays spendable until this runs; hourly bounds that to the hour rather than a day. A
    # doubled tick lapses nothing twice. :11 shares its minute with no other fleet walk.
    _cron(
        traced_job(expire_credit_lots),
        walk=fleet_wide("one tenant_session per organization, then one per due lot"),
        minute={11},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-1049. The webhook breaker: a destination whose every delivery failed for three days
    # is paused and its owner told. Hourly; a doubled tick pauses nothing twice.
    _cron(
        traced_job(pause_failing_endpoints),
        walk=fleet_wide("one tenant_session per organization, one streak read per endpoint"),
        minute={BREAKER_SWEEP_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-1049. The events feed keeps 30 days; older rows go, daily, account by account.
    _cron(
        traced_job(sweep_integration_events),
        walk=fleet_wide("one tenant_session per organization, bounded deletes"),
        hour={FEED_SWEEP_HOUR},
        minute={FEED_SWEEP_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE WEEKLY QA SPOT-CHECK (SURFACES §1): 5% of every client's calls, drawn so the
    # draw can be re-run and checked (`apps/api/quality/sampling.py`). Monday, early.
    #
    # **The schedule does not decide which week is sampled** — `qa_sampling.closed_weeks`
    # does, from the firing instant converted to IST, and it only ever asks for weeks
    # that have CLOSED. That matters because arq evaluates cron fields in the WORKER
    # timezone (`WorkerSettings.timezone`, IST since D-709); a schedule whose correctness
    # depended on that setting would sample a partial week the day it moved. Monday 07:20
    # IST is well after the week boundary, and the draw is right whatever the zone.
    #
    # `max_tries` EXPLICIT for for its neighbours' reason:
    # `cron()` defaults it to 1 and `WorkerSettings.max_tries` does not reach a function
    # carrying its own. A sampling tick that gave up on its first failure would leave a
    # week undrawn with every screen still green. Verified against a real
    # `arq.worker.Worker` in `tests/qa_sampling_test.py`, not asserted by this comment.
    _cron(
        traced_job(draw_qa_samples),
        walk=fleet_wide("one tenant_session per organization, under a time budget"),
        weekday={0},
        hour={7},
        minute={20},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE WEEKLY KNOWLEDGE DIGEST. What callers asked, as counts drawn from our own closed
    # enums and the client's own extraction schema — never from a transcript
    # (`apps/api/kb/patterns.py` is the guard and carries the argument).
    #
    # Monday morning, and the schedule does NOT decide which week is summarised: arq
    # evaluates cron fields in the WORKER's timezone, so `kb_aggregation.closed_week`
    # converts the firing instant to IST and only ever asks for the seven days that have
    # already closed. The same separation `draw_qa_samples` above makes, for the same
    # reason.
    #
    # `max_tries` EXPLICIT for its neighbours' reason: `cron()` defaults it to 1 and
    # `WorkerSettings.max_tries` does not reach a function carrying its own. This one is
    # weekly, so a tick finished by its first transient error is not a job that self-heals
    # in half an hour — it is a week in which no client heard anything.
    _cron(
        traced_job(send_agent_knowledge_digests),
        walk=fleet_wide("one tenant_session and one SMTP send per live agent"),
        weekday={DIGEST_WEEKDAY},
        hour={DIGEST_HOUR},
        minute={DIGEST_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # Pip's weekly summary of each account, from counts only (`workers/weekly_summary`).
    # `closed_week` picks the week from the firing instant in IST, as the digest above does.
    # Retrying is safe: a week with its row is skipped under an advisory lock, so a retried
    # tick pays for no account twice.
    _cron(
        traced_job(write_weekly_summaries),
        walk=fleet_wide("one tenant_session and one model call per account with a live agent"),
        weekday={SUMMARY_WEEKDAY},
        hour={SUMMARY_HOUR},
        minute={SUMMARY_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # OPERATIONS §4's cert-expiry alarm. DAILY and not hourly: the quantity it measures
    # moves once a day, and certbot's own renewal timer runs twice a day — a check that
    # ran more often would only re-discover the same number and spend the alert path's
    # dedupe window on it. 09:05, after the nightly retention jobs have finished with the
    # database and well before anybody would act on the result.
    #
    # `max_tries` EXPLICIT for the reason its neighbours give: `cron()` defaults it to 1.
    # This job is idempotent to the point of being read-only — one TLS handshake — so a
    # retried attempt costs nothing and a lost one costs a day of not knowing.
    _cron(
        traced_job(check_tls_expiry),
        walk=bounded("one TLS handshake per configured hostname"),
        hour={9},
        minute={5},
        max_tries=WORKER_MAX_TRIES,
    ),
    # Retention is a legal obligation, not a cleanup task: without this the
    # policies we promise in the DPA are only a table (SEC-COMP §4).
    #
    # `max_tries` EXPLICIT, and the omission this corrects (P6.2) mattered more here than
    # on any of its neighbours — `cron()` defaults it to 1, `WorkerSettings.max_tries`
    # does not reach a function carrying its own, and the neighbours above and below make
    # this exact argument four times while the one job that is a LEGAL obligation went
    # without. Two ways it bit: a container swap cancels the in-flight job, which requeues
    # and then fails its pickup with `job_try=2 > 1`; and any error inside the sweep
    # finished the job on its first attempt. The other four crons that failed this way
    # self-heal on their next tick. This one and `sweep_expired` are gone until tomorrow,
    # which is a night's expired recordings, transcripts and leads still held — so
    # `apply_retention` also alerts on a non-zero failure count now, because a retry
    # ladder that runs out still has to tell somebody.
    _cron(
        traced_job(apply_retention),
        walk=fleet_wide(
            "one tenant_session per tenant that can hold call data, under a time budget"
        ),
        hour={8},
        minute={40},
        max_tries=WORKER_MAX_TRIES,
    ),
    # TRIALS THAT HAVE RUN OUT, AND THE ERASURES THEY MAKE DUE (D-536). 07:33, off every
    # other fleet-wide minute, because this one walks every organization under a
    # `WalkBudget` it must finish inside. Ahead of
    # the retention sweep at 08:40 rather than after it, so an erasure this tick files can
    # be picked up by tonight's retention pass instead of tomorrow's — the two are days
    # apart in effect, but the ordering is free and the shorter path is the one a data
    # principal is owed.
    #
    # IT IS BOOKKEEPING, WHICH IS WHY A DAILY TICK IS ENOUGH. A trial past its end date has
    # already stopped bypassing the credit gate (`billing/trials.TrialState.is_active` asks
    # the clock as well as the status), so lateness here costs a stale word on a screen and
    # never a free minute.
    #
    # `max_tries` EXPLICIT for `apply_retention`'s reason: `cron()` defaults it to 1 and
    # `WorkerSettings.max_tries` does not reach a function carrying its own. A tick that
    # gave up on its first transient error would leave a client's trial reading as running
    # for another day and an erasure that is due unfiled.
    # D-827. Daily: every account not on a trial whose business examples were last looked
    # at 15 days ago gets the scheduled check queued; the run writes new copy only when the
    # inputs changed. Idempotent per day (`enqueue_outbox_once`), so a retried tick queues
    # nothing twice.
    _cron(
        traced_job(sweep_business_copies),
        walk=fleet_wide("one tenant_session per open organization, under a time budget"),
        hour={10},
        minute={44},
        max_tries=WORKER_MAX_TRIES,
    ),
    # Hourly: a repair pass for each open line or campaign script not checked in its current
    # form (`agents/script_heal`), most of which find no fault and ask no model.
    # `script_heal.HOLDERS_PER_TICK` bounds the passes queued. Retrying is safe: queueing a
    # pass already queued is a no-op (`agents/agent_pass`).
    _cron(
        traced_job(sweep_script_heal),
        walk=bounded(
            "one admin read (`script_heal_scan`, an in-database loop), then one "
            "tenant_session per account with work, at most `HOLDERS_PER_TICK` holders, "
            "resuming after the last one reached"
        ),
        minute={SCRIPT_HEAL_SWEEP_MINUTE},
        second={45},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-1089. Hourly: one step of the speech-habit fix queued for each agent with a block
    # being watched or a habit on enough calls (`workers/speech_heal`), run as the playbook
    # `speech_habit_fix` so its kill switch reaches it. Retrying is safe: each agent's step
    # is queued once per IST hour (`enqueue_outbox_once`).
    _cron(
        traced_job(healer_sweep(heal_speech_habits)),
        walk=bounded(
            "one admin read (`call_mistake_scan`, `agent_speech_heal_scan`, in-database "
            "loops), then one tenant_session per due agent, at most `AGENTS_PER_TICK`"
        ),
        minute={27},
        second={15},
        max_tries=WORKER_MAX_TRIES,
    ),
    # Hourly: one healer item per call mistake that still reaches callers, closed once enough
    # calls do not show it (`workers/call_mistake_watch`).
    _cron(
        traced_job(watch_call_mistakes),
        walk=bounded("one admin read of the mistakes board (in-database loops), one write"),
        minute={CALL_MISTAKE_WATCH_MINUTE},
        second={15},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-896. Daily: every open client's facts known by heart are chosen again, because what
    # callers ask moves with the calls. Idempotent per IST day (`enqueue_outbox_once`); a
    # choice that changes nothing republishes nothing.
    _cron(
        traced_job(sweep_hot_facts),
        walk=fleet_wide("one tenant_session per open organization, under a time budget"),
        hour={HOT_FACTS_SWEEP_HOUR},
        minute={HOT_FACTS_SWEEP_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-936. Hourly in the IST working day: one bulk `detect_pip_notes` per open account,
    # keyed by account and hour so a retried tick queues nothing twice. In-app notes only.
    _cron(
        traced_job(sweep_pip_notes),
        walk=fleet_wide("one directory read, then one bulk enqueue per open organization"),
        hour=set(PIP_NOTES_SWEEP_HOURS),
        minute={PIP_NOTES_SWEEP_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(sweep_trials),
        walk=fleet_wide("one tenant_session per organization, under a time budget"),
        hour={7},
        minute={33},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-685. HOURLY, because the trial-ending email is due about 24 hours before a trial's
    # end and trials end at any minute of the day; the daily sweep above would send it
    # anywhere from 0 to 24 hours ahead. Each send is claimed on the trial row, so a
    # retried tick cannot mail twice.
    _cron(
        traced_job(send_trial_ending_notices),
        walk=fleet_wide("one tenant_session per organization, under a time budget"),
        minute={ENDING_SWEEP_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-538. HOURLY. THE MINUTE COMES FROM THE MODULE (`account_closure.SWEEP_MINUTE`),
    # the convention its neighbours follow.
    #
    # The grace window is a PROMISE WITH A DATE ON IT and it has to hold in both
    # directions: an account must not be erased before the date the client was given, and
    # a client who asked us to erase now (`bring_erasure_forward`) must not wait until
    # 08:40 for a deadline they set for this afternoon. An hour is the coarsest tick that
    # keeps "erased on the date we told you" true either way.
    #
    # `max_tries` EXPLICIT for its neighbours' reason: `cron()` defaults it to 1 and
    # `WorkerSettings.max_tries` does not reach a function carrying its own. The next tick
    # IS a sufficient retry here — the sweep is a re-readable query over a durable column
    # and `request_tenant_erasure` dedupes on the open request — but an hour of an
    # overdue erasure is an hour past a date we published to a client, so the ladder runs
    # first and the tick is the backstop rather than the only recovery.
    _cron(
        traced_job(sweep_due_erasures),
        walk=bounded(
            "one admin read, then one tenant_session per due closure, capped at SWEEP_BUDGET; "
            "then the same over one page of erased accounts"
        ),
        minute={ERASURE_FILING_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # The two infra tables `apply_retention` structurally cannot reach, because neither
    # has a `tenant_id` to sweep inside (P6.7). Until this existed nothing anywhere
    # deleted a row from `outbox_messages` or `webhook_inbox_events` — an unbounded copy
    # of lead names, numbers and call summaries sitting outside every retention policy a
    # tenant can set. AFTER `apply_retention` and not before: an outbox row is the
    # promise of a side effect, and pruning promises before the sweep that may still be
    # making them is an ordering nobody would be able to reason about at 08:00.
    # `max_tries` EXPLICIT for the reason its neighbour above spells out at length.
    # THE ALARM EPISODE CLOSER (D-591). Ten-minutely, because a clear notice an hour late
    # is a clear notice nobody connects to the incident it ends — and because the episode
    # has to be CLOSED before the same condition recurring can mail again, so the lag here
    # is the lag on "it broke, then it broke again". Off the :00/:05 minutes the poller
    # and the stall reporter hold.
    #
    # `max_tries` EXPLICIT for its neighbours' reason: `cron()` defaults it to 1 and
    # `WorkerSettings.max_tries` does not reach a function carrying its own. Retrying is
    # safe — the close is a single `UPDATE ... RETURNING ... FOR UPDATE SKIP LOCKED`, so a
    # retried tick announces only the episodes it actually closed.
    _cron(
        traced_job(sweep_alert_clears),
        walk=bounded("one untenanted session, one bounded batch of alert episodes"),
        minute={2, 12, 22, 32, 42, 52},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE AUTO-HEALER (D-701). Every minute it opens incidents for open alarms a playbook
    # answers, advances every due incident one step, pages the founder and tells clients
    # about their line; the seven repair sweeps above run as its playbooks through
    # `healer_sweep`. The scorer turns real calls into per-agent health four times an hour,
    # two minutes after each fifteen-minute window closes, on minutes no other walk uses.
    _cron(
        traced_job(run_healer),
        walk=bounded(
            "one claimed batch of due incidents, the open alarm episodes, and the clients "
            "owed a notice, each capped per tick"
        ),
        second={25},
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(score_agent_health),
        walk=fleet_wide("one tenant_session per organization, then one per affected agent"),
        minute=set(SCORE_MINUTES),
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(prune_reliability_tables),
        walk=bounded("one untenanted session, batched deletes"),
        hour={9},
        minute={10},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE DRIFT SWEEP (D-123). `engine_drift_for` was on-demand only, so the two
    # divergences a publish-time read-back structurally cannot see — an agent edited in
    # the VENDOR'S dashboard, and a publish that failed on our side after the vendor
    # committed — stayed wrong until somebody opened that one agent's screen.
    #
    # `minute` comes FROM the module rather than being written here, for the reason
    # `dispatch_campaign_tick`'s `second` does: `engine_reconciliation` reasons about its
    # own interval — it asserts at import that a tick's worst case fits inside it, which
    # is what lets it skip the Redis lease the campaign tick needs — and two places
    # writing "30 minutes" is how that assertion stops being true.
    #
    # `max_tries` EXPLICIT, for its neighbours' reason: `cron()`
    # defaults it to 1, so a sweep that gave up on its first failure would leave every
    # client's live agent unwatched with the console still green.
    _cron(
        traced_job(healer_sweep(sweep_engine_drift)),
        walk=bounded("one claimed batch of drift candidates, capped per tick"),
        minute=set(SWEEP_MINUTES),
        max_tries=WORKER_MAX_TRIES,
    ),
    # WHO TAKES A HANDED-OVER CALL, pushed when a shift begins or ends to a platform that holds
    # the number itself. Opening hours are written to the minute and almost always on a multiple
    # of five, so it runs just after each; the sweep above is what is left if it fails.
    _cron(
        traced_job(push_handover_shifts),
        walk=every_tick(
            "nothing while no platform in reach holds the number; else one tenant_session per "
            "account with an agent there, and a save per agent whose shift just changed"
        ),
        minute=set(HANDOVER_PUSH_MINUTES),
        second={5},
        max_tries=WORKER_MAX_TRIES,
    ),
    # OWNER-ID FILES PAST THEIR 30-DAY HOLD (D-692). A person's ID image held after its
    # stated life is a broken promise, so `max_tries` is explicit for its neighbours'
    # reason and the job alerts on give-up.
    # The API activity log (W2.8, D-1047): the request stream into `api_requests` every
    # minute, and the 30-day retention once a night. Retrying either is safe: the flush is
    # idempotent on the stream id and the sweep deletes by age.
    _cron(
        traced_job(flush_api_requests),
        walk=bounded(
            "at most FLUSH_BATCHES stream reads, one tenant_session per account in each batch"
        ),
        second=set(API_REQUESTS_FLUSH_SECOND),
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(sweep_api_requests),
        walk=fleet_wide("one admin read of the directory, then one tenant_session per account"),
        hour=set(API_REQUESTS_SWEEP_HOUR),
        minute=set(API_REQUESTS_SWEEP_MINUTE),
        max_tries=WORKER_MAX_TRIES,
    ),
    _cron(
        traced_job(sweep_abandoned_owner_ids),
        walk=bounded(
            "one untenanted read of at most BATCH held owner-ID rows, then one "
            "tenant_session per file"
        ),
        hour=set(PURGE_HOUR),
        minute=set(PURGE_MINUTE),
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-1126. Each client's sub-account at the phone company is still there and switched on,
    # and a closed client's is deleted once nothing is left in it.
    _cron(
        traced_job(check_carrier_accounts),
        walk=fleet_wide("one directory read, then one tenant_session per organization"),
        hour={CARRIER_ACCOUNT_HOUR},
        minute={CARRIER_ACCOUNT_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-1117. What the phone companies decided about clients' documents. A landline application is
    # typically answered within minutes, so four times an hour.
    _cron(
        traced_job(check_number_applications),
        walk=fleet_wide("one directory read, then one tenant_session per organization"),
        minute=set(NUMBER_APPLICATION_MINUTES),
        second={45},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-932. A KYC review waiting more than a day raises `kyc_review_overdue`. Every 30
    # minutes, inside the alarm's one-hour quiet period, so one episode spans the wait and
    # mails once. :09/:39 are free of every other fleet-wide walk.
    _cron(
        traced_job(alarm_overdue_kyc_reviews),
        walk=fleet_wide("one directory read, then one tenant_session per organization"),
        minute=set(KYC_OVERDUE_MINUTES),
        second={30},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-937. Pip's scores over the last day; an area rated down or failing its actions raises
    # `copilot_quality_low`. Hourly, inside the alarm's quiet period, so one episode per area.
    _cron(
        traced_job(alarm_copilot_quality),
        walk=fleet_wide(
            "one copilot_quality_scan statement entering each organization, bounded by "
            "ops/copilot_quality.MAX_ANSWERS, plus one admin-table read"
        ),
        minute=set(COPILOT_QUALITY_MINUTE),
        second={45},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE ENGLISH GLOSS SWEEP. Not a drift sweep — it is INGESTION, finishing a chunk that
    # arrived without the one derived field retrieval needs. `apps/workers/kb_gloss.py`
    # carries the measurement: a Tenglish question (the form Saaras returns, so the form
    # production actually produces) retrieves a Telugu-script chunk at recall@1 0.250
    # unaided and 0.750 with the gloss, and on this repo's token-overlap ranker it retrieves
    # nothing at all. An unregistered cron here is not a dormant feature: every chunk stays
    # `pending` forever, `search_knowledge` silently keeps answering nothing to half its
    # questions, and the column reads as shipped in every review.
    #
    # `minute` comes FROM the module for its neighbours' reason — two places writing "twice
    # hourly" is how the module's own clearance argument stops being true. `max_tries`
    # EXPLICIT because `cron()` defaults it to 1 and `WorkerSettings.max_tries` does not
    # reach a function registered here; the tick's own failure is a worklist read, which is
    # exactly the kind a retry fixes.
    _cron(
        traced_job(write_knowledge_glosses),
        walk=fleet_wide(
            "one tenant_session per tenant with a gloss worklist row, plus a model call"
        ),
        minute=set(GLOSS_MINUTES),
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE EXTERNAL SEARCH INDEX SWEEP (box 3, TRD §6.3). The backstop
    # for a publish path that deliberately CANNOT fail a publish: when box 3 refuses, the
    # client's knowledge is live everywhere and their dashboard search is one store behind —
    # or, on a withdrawal, one store ahead. Unregistered, that divergence is permanent for
    # the two causes that raise no event at all: a gloss landing after the publish (which
    # changes the text we sent) and retention DELETEing a source (whose vendor copy is not a
    # row in this database and does not cascade).
    #
    # A NO-OP until an operator configures box 3 AND attests an embedding price — the tick
    # asks `supermemory_indexer` once and returns, so registering it costs an idle
    # deployment one tenant listing twice an hour.
    #
    # `minute` comes FROM the module for its neighbour's reason, and sits AFTER the gloss
    # sweep so a chunk glossed on this hour's tick is re-sent once with its English rather
    # than once without and once with. `max_tries` EXPLICIT: `cron()` defaults it to 1 and
    # `WorkerSettings.max_tries` does not reach a function registered here.
    _cron(
        traced_job(sync_knowledge_index),
        walk=fleet_wide(
            "one tenant_session per tenant holding knowledge, plus one vendor round trip "
            "per document whose digest actually moved"
        ),
        minute=set(INDEX_SYNC_MINUTES),
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE UPLOAD SWEEP (D-534), and it is two jobs that are one job seen twice: re-drive an
    # ingestion that stalled, and re-read a client's LINK to see whether the page still
    # says what they approved. Both walk `kb_uploads` asking "does this row still reflect
    # reality", which is why they share a tick rather than a second registration.
    #
    # It is the self-healing half of the feature, and the states it exists for are ordinary
    # rather than exotic: an upload that landed before the client had published their agent
    # (nowhere to put the knowledge yet), a worker restarted mid-publish, and a menu page
    # the client's web designer edited without telling anybody. Without it each of those is
    # a row that sits at `received` for ever with a screen saying "processing".
    #
    # `minute` comes FROM the module for its neighbours' reason, and `max_tries` is
    # EXPLICIT because `cron()` defaults it to 1 — a sweep that gave up on its first
    # failure would leave every stalled upload unattended until somebody noticed.
    _cron(
        traced_job(sweep_kb_uploads),
        walk=bounded(
            "two untenanted reads and one per-tenant read, each capped per tick, then one "
            "session per tenant named in them"
        ),
        minute=set(KB_UPLOAD_SWEEP_MINUTES),
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE EMBEDDING SWEEP (D-502). The gloss sweep's sibling on the same table and the
    # second half of ingestion: the publish transaction writes `kb_chunks.tsv`, this buys
    # the vector beside it. An unregistered cron here is not a dormant feature — every
    # published chunk stays `pending` for ever, the dashboard's knowledge search answers
    # from its keyword arm alone while every screen reports a hybrid store, and the column
    # reads as shipped in review. It runs AFTER the gloss in the same half-hour (:08 against
    # :12) and skips chunks whose gloss is still pending, so a Telugu chunk is embedded with
    # its English retrieval key rather than without it.
    #
    # `minute` comes FROM the module for its neighbours' reason — two places writing "twice
    # hourly" is how the module's own clearance argument stops being true. `max_tries`
    # EXPLICIT because `cron()` defaults it to 1 and `WorkerSettings.max_tries` does not
    # reach a function registered here; the tick's own failure is a worklist read, which is
    # exactly the kind a retry fixes.
    _cron(
        traced_job(embed_knowledge_chunks),
        walk=fleet_wide(
            "one tenant_session per tenant with unembedded chunks, plus an embedding call"
        ),
        minute=set(EMBED_MINUTES),
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE CALLER-DATA INGESTION SWEEP (D-503) — the same job one corpus over: it projects
    # what a client's CALLERS said into `caller_chunks` and buys the vector beside it. An
    # unregistered cron here is not a dormant feature but a broken one that reads as shipped:
    # every projection stays `pending` for ever, the CRM and transcript search screens answer
    # from their keyword arm alone while every surface reports a hybrid store, and nothing
    # anywhere says so.
    #
    # `minute` comes FROM the module for its neighbours' reason — two places writing "twice
    # hourly" is how the module's own clearance argument (:13 and :43 are the last minutes no
    # other O(tenants) fan-out uses) stops being true. `max_tries` EXPLICIT because `cron()`
    # defaults it to 1 and `WorkerSettings.max_tries` does not reach a function registered
    # here; the tick's own failure is a worklist read, which is exactly the kind a retry fixes.
    _cron(
        traced_job(embed_caller_chunks),
        walk=fleet_wide(
            "one tenant_session per tenant with unembedded caller chunks, plus an embedding call"
        ),
        minute=set(CALLER_EMBED_MINUTES),
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE MONTHLY PLATFORM FEE (D-707). Hourly, so a client who becomes liable mid-month is
    # raised the fee within the hour and each notice lands on its own fee's grace clock
    # (`apps/workers/billing.py`). A no-op while the ops switch is off. A failing client is
    # simply asked again next hour: raising is idempotent and the notices are claimed.
    _cron(
        traced_job(issue_platform_fees),
        walk=fleet_wide("one tenant_session per live organization, under a time budget"),
        minute={FEE_SWEEP_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # THE PAYMENT WEBHOOK THAT NEVER ARRIVES. Every other alarm on the top-up path fires
    # from inside the webhook handler and therefore needs the delivery to reach us first;
    # a webhook registered against the wrong hostname trips none of them, and the first
    # notice was the client saying they had paid. This sweep is the only reader of
    # `topup_attempts` that pages anybody (`apps/workers/topup_settlement.py` carries the
    # whole argument, including why it cannot reconcile against the provider).
    #
    # `max_tries` EXPLICIT for its neighbours' reason: `cron()` defaults it to 1, and a
    # money watch that gave up on its first database blip would leave every payment
    # unwatched for the half-hour with every screen green.
    _cron(
        traced_job(sweep_topup_settlement),
        walk=fleet_wide("one tenant_session per organization, under a time budget"),
        minute=set(SETTLEMENT_MINUTES),
        max_tries=WORKER_MAX_TRIES,
    ),
    # Webhooks that are set up and stopped being heard or started being refused.
    _cron(
        traced_job(watch_webhooks),
        walk=bounded("one read of the inbox and one small hash per webhook"),
        minute=set(WATCH_MINUTES),
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-699. Auto-recharge: a wallet below its threshold gets ONE recharge started; a
    # charge Razorpay never answered is failed; a mandate whose token webhook was lost is
    # read back. Bounded: it walks opted-in tenants only.
    _cron(
        traced_job(sweep_auto_recharge),
        walk=bounded("the auto_recharge_settings and pending-charge rows, one session each"),
        minute=set(AUTO_RECHARGE_MINUTES),
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-1131. Each client's closed month is issued as an invoice with its serial, once
    # `invoice_issue_delay_days` have passed. Daily is enough: a month needs issuing once,
    # and a month asked again the next day loses nothing. Issuing is idempotent per
    # client-month, so a retried tick issues nothing twice.
    _cron(
        traced_job(issue_invoices),
        walk=fleet_wide("one tenant_session per organization, under a time budget"),
        hour={ISSUE_HOUR_IST},
        minute={ISSUE_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # D-699. The daily Razorpay reconciliation: a captured payment whose webhook was lost
    # is credited by the webhook's own path; anything unexplained alarms.
    _cron(
        traced_job(reconcile_razorpay),
        walk=bounded("three Razorpay listings, then one session per unmatched payment"),
        hour={RECONCILE_HOUR_IST},
        minute={RECONCILE_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
    # UNBILLABLE DEBT, SWEPT HOURLY. A leg refused for want of an attested price is
    # permanent on an append-only ledger, and the event that makes it settleable — an
    # operator typing the price into the ops console — reaches this system through no
    # channel at all. So the demands parked by `settle_call` are simply re-offered to the
    # rate card, hourly, for the 90 days the outbox keeps them.
    #
    # `bounded` and not `fleet_wide`: the scan is ONE untenanted read capped at
    # `SWEEP_BATCH`, and a session is opened only for a tenant that appears in that batch —
    # so the cost is set by the number of unpriced legs, not by the client list.
    #
    # `max_tries` EXPLICIT for its neighbours' reason: `cron()` defaults it to 1 and
    # `WorkerSettings.max_tries` does not reach a function carrying its own. Re-running is
    # free and safe — every verdict is idempotent and a second pass answers
    # `already_metered` — and a money sweep that gave up on its first pool blip would leave
    # the debt for another hour with nothing on a screen to say so.
    # THE ONE-TIME TRANSLATION BACKFILL (founder decision 3, 11 Oct 2026): calls of the
    # last 30 days left without English because the worker could not see the console's keys
    # before 10 Oct 23:13 IST. Each call is queued once, newest first, at our cost
    # (`workers/call_translation`); once none are left a tick is one read per client.
    _cron(
        traced_job(backfill_call_translations),
        walk=fleet_wide("one tenant_session per live organization, then at most twenty enqueues"),
        minute={TRANSLATION_BACKFILL_MINUTE},
        max_tries=WORKER_MAX_TRIES,
    ),
]


#: `ARQ_JOB_FAILED_TEMPLATE` (`core.logging`, which also withholds its message) is arq's
#: template for a job that ended by RAISING. Arg 2 is the class name (`arq/worker.py:630`).
#:
#: NOT every exception: a job that raises anything else has its own retry ladder, its own
#: `alert()` on the last attempt, and `job_retries_exhausted` above as the backstop —
#: alerting here as well would page twice for every transient failure and mute the handler
#: inside a week. `TimeoutError` is the one class no job can report for itself, because it
#: means arq cancelled the coroutine that would have done the reporting. A job that raises
#: `TimeoutError` from its OWN `wait_for` is caught here too; that is a terminal job
#: failure with no owner either, so it is the right side to be wrong on.
ARQ_TIMEOUT_EXCEPTION = "TimeoutError"

#: The two ways arq itself ends a job WITHOUT the job's own code running, mapped to the
#: alert code an operator would search for. Keyed by the LOGGING FORMAT STRING rather than
#: by the rendered message, because the format string is a literal in arq's source: it
#: cannot be spoofed by a job id and it does not shift when the arguments do.
#:
#: WHY THIS EXISTS AT ALL. The docstring at the top of this file establishes that the
#: alert on exhaustion is a property of each JOB, not of the queue — and that is right for
#: every path where the job's code is running. These two are the paths where it is NOT:
#:
#:   * `function ... not found` — an enqueue for a name no worker registers. arq accepts
#:     the enqueue, then drops the job with a warning. The job's own code never executes,
#:     so no per-job `alert()` can possibly fire. `scripts/check_job_wiring.py` is the
#:     static gate that stops this shipping; this is the runtime backstop for the case it
#:     structurally cannot see — a producer deployed against a worker that has not been
#:     restarted yet.
#:   * `max N retries exceeded` — the ladder ran out, and arq refuses the pickup BEFORE
#:     calling the function (`Worker.run_job` checks `job_try > max_tries` first, and does
#:     not run `on_job_start`/`on_job_end` on that path). Every job that raises `Retry`
#:     until its last attempt therefore has a terminal state its own code cannot alert
#:     from, and a cron cancelled at `job_timeout` — which arq requeues as a retry — walks
#:     straight into it. That is `apply_retention` gone until tomorrow in silence, which
#:     is the exact failure P6.2 fixed from the other direction.
#:
#: NOT a second DLQ, and not a second alert path: it is one more CALL SITE of the one
#: `alert()` (BACKEND-PATTERNS §8). It stores nothing, reads nothing and touches neither
#: Postgres nor Redis, which is the property that keeps it working on the night the thing
#: it is reporting is the queue.
#:   * `failed, TimeoutError` — the job overran `WorkerSettings.job_timeout` and
#:     `asyncio.wait_for` cancelled it (arq 0.28.0, `arq/worker.py:598,630`, read from the
#:     installed source). `TimeoutError` is none of `Retry`, `RetryJob` or
#:     `CancelledError`, so `retry_jobs` does not apply and the job is FINISHED ON ITS
#:     FIRST ATTEMPT whatever `max_tries` says — and the coroutine that would have alerted
#:     is the one that was cancelled, so no per-job `alert()` can reach an operator
#:     either. `apply_retention` is the worked example: registered at 03:40, killed at
#:     03:45, its own truncation alarm sits after the sweep returns and therefore never
#:     ran, and the tail of an ORDERED tenant list went unswept every night in silence.
ARQ_TERMINAL_MESSAGES: dict[str, str] = {
    "job %s, function %r not found": "job_function_not_registered",
    "%6.2fs ! %s max retries %d exceeded": "job_retries_exhausted",
    ARQ_JOB_FAILED_TEMPLATE: "job_killed_at_timeout",
}

#: Jobs and crons this release no longer runs, because the engine they served is retired
#: (D-1124) or another job does their work. A job of one of these names queued by the release
#: before is dropped by arq as `function not found` without a retry; it is logged here
#: rather than alarmed, because an operator can do nothing about it and every one of them is
#: expected once, right after the deploy. A name not on this list still alarms: that is a producer
#: ahead of its worker. Outbox rows for these names are dead-lettered, payload kept, by
#: `reliability.service.claim_outbox_batch` after `OUTBOX_UNKNOWN_JOB_GRACE`.
RETIRED_JOBS: Final[frozenset[str]] = frozenset(
    {
        "delete_engine_call_content",
        "erase_engine_contact",
        "erase_tenant_at_engine",
        "ingest_engine_notice",
        "ingest_engine_opt_out",
        "ingest_engine_problem",
        "ingest_engine_workspace_event",
        "move_agents_to_workspace",
        "move_engine_number",
        "offboard_engine_workspace",
        "poll_business_details_in_review",
        "provision_engine_workspace",
        "push_engine_dnc",
        "push_own_model_key",
        "push_own_model_key_to_workspace",
        "push_studio_voice_key",
        "push_studio_voice_key_to_workspace",
        "push_voice_comparison_key",
        "reconcile_engine_charges",
        "reconcile_engine_webhooks",
        "remove_engine_dnc",
        "retry_engine_workspaces",
        # A saved test runs with the agent's other tests (`run_agent_test_conversations`).
        "run_agent_test_cases",
        "submit_engine_business_details",
        "sweep_agent_moves",
        "sweep_engine_retention",
        "sweep_engine_workspaces",
        "sweep_kb_drift",
        "sweep_kb_orphans",
        "sweep_own_model_workspaces",
        "sweep_studio_workspaces",
        "sync_engine_call_lines",
        "sync_engine_retention",
    }
)

#: arq names a cron's job `cron:<function>` (`arq.cron.cron`).
_CRON_PREFIX: Final = "cron:"


def _retired_job(record: logging.LogRecord) -> str | None:
    """The retired job a `function not found` record names, or None. Defensive for
    `_exception_class`'s reason."""
    args = record.args
    if not isinstance(args, tuple) or len(args) < 2:
        return None
    name = str(args[1]).removeprefix(_CRON_PREFIX)
    return name if name in RETIRED_JOBS else None


#: How much of arq's rendered message rides the alert. Bounded because the message
#: interpolates a job id, and a job id is `"<job>:<natural key>"` — ids only by
#: construction (`core/queue.job_id_for`), but an alert body is forwarded further than a
#: log line is and a bound costs nothing (hard rule 6).
_ARQ_DETAIL_CHARS = 200


def _exception_class(record: logging.LogRecord) -> str | None:
    """The exception class name arq interpolated, or None if this record is not shaped
    like one. Defensive because a logging handler that raises inside arq's own exception
    handling turns one failure into two."""
    args = record.args
    if isinstance(args, tuple) and len(args) >= 3:
        return str(args[2])
    return None


class _ArqTerminalFailureAlerter(logging.Handler):
    """Turn arq's own terminal-failure warnings into alerts.

    A `logging.Handler` rather than a fork of arq or a poll of Redis job keys, because
    arq offers no hook on either path and the warning is the only signal it emits. The
    handler matches on `record.msg` — the unformatted template — so it reads arq's
    intent rather than grepping a rendered string; `tests/worker_terminal_alert_test.py`
    pins both templates against the installed `arq.worker` source, so an upgrade that
    rewords them fails the build instead of silently unhooking this.
    """

    def emit(self, record: logging.LogRecord) -> None:
        code = ARQ_TERMINAL_MESSAGES.get(str(record.msg))
        if code is None:
            return
        if code == "job_killed_at_timeout" and _exception_class(record) != ARQ_TIMEOUT_EXCEPTION:
            # The same template carries every other unhandled exception — see
            # `ARQ_JOB_FAILED_TEMPLATE` for why only the timeout is alerted from it.
            return
        if code == "job_function_not_registered" and (retired := _retired_job(record)):
            log.info("retired_job_dropped", extra={"job": retired})
            return
        # `alert()` never raises (its own contract), so nothing here can turn a logging
        # call inside arq's exception handling into a second failure.
        alert("WORKER_TERMINAL", code, detail=record.getMessage()[:_ARQ_DETAIL_CHARS])


def install_arq_terminal_alerter(logger_name: str = "arq.worker") -> bool:
    """Attach the handler once. Returns whether it was newly attached.

    Idempotent because `startup` runs per worker process and a test may call it too; two
    handlers would double every alert, which is how a real signal starts getting muted by
    the operator it is for.
    """
    target = logging.getLogger(logger_name)
    if any(isinstance(handler, _ArqTerminalFailureAlerter) for handler in target.handlers):
        return False
    target.addHandler(_ArqTerminalFailureAlerter(level=logging.WARNING))
    return True


async def startup(ctx: dict[str, Any]) -> None:
    observability = await _boot("workers")
    ctx[REGISTERED_JOBS] = frozenset(getattr(fn, "__name__", "") for fn in FUNCTIONS)
    # Main worker only: one process queues the platform walk per deploy, and the bulk
    # worker starting alongside it would only ask for the same walk again.
    await apply_platform_prompt_on_start()
    await queue_upgrade_on_start()
    _log_start(observability, jobs=len(FUNCTIONS), crons=len(CRON_JOBS))


#: ctx keys for the bulk worker's advertisement (`core/queue.advertise_bulk_consumer`).
_BULK_INSTANCE = "bulk_consumer_instance"
_BULK_ADVERTISER = "bulk_consumer_advertiser"


def _bulk_job_names() -> frozenset[str]:
    return frozenset(getattr(fn, "__name__", "") for fn in BULK_FUNCTIONS)


async def _keep_advertising(redis: Any, instance: str) -> None:
    """Refresh this process's advertisement until shutdown cancels it. A failed refresh is
    logged and retried: the key's TTL makes a silent worker stop counting, which holds bulk
    jobs in the outbox rather than losing them."""
    while True:
        await asyncio.sleep(BULK_CONSUMER_REFRESH_S)
        try:
            await advertise_bulk_consumer(redis, instance, _bulk_job_names())
        except Exception as exc:
            log.warning("bulk_consumer_advertise_failed", extra={"error": type(exc).__name__})


async def bulk_startup(ctx: dict[str, Any]) -> None:
    observability = await _boot("workers-bulk")
    instance = f"{socket.gethostname()}:{os.getpid()}"
    # Advertised only once the boot above succeeded, so the dispatcher never routes to a
    # worker that is about to fail its own startup.
    await advertise_bulk_consumer(ctx["redis"], instance, _bulk_job_names())
    ctx[_BULK_INSTANCE] = instance
    ctx[_BULK_ADVERTISER] = asyncio.create_task(_keep_advertising(ctx["redis"], instance))
    _log_start(observability, jobs=len(BULK_FUNCTIONS), crons=0)


async def bulk_shutdown(ctx: dict[str, Any]) -> None:
    """Withdraw first, so the dispatcher holds new bulk jobs while this release drains."""
    advertiser = ctx.pop(_BULK_ADVERTISER, None)
    if advertiser is not None:
        advertiser.cancel()
    instance = ctx.pop(_BULK_INSTANCE, None)
    if instance is not None:
        with suppress(Exception):
            await withdraw_bulk_consumer(ctx["redis"], instance)
    await shutdown(ctx)


def _log_start(observability: str, *, jobs: int, crons: int) -> None:
    missing = runtime_config_missing_keys()
    if missing:
        # Log, do not die. `/healthz/ready` is the go-live gate.
        log.warning("worker_started_degraded", extra={"missing_config": missing})
    log.info(
        "worker_start",
        extra={
            "jobs": jobs,
            "crons": crons,
            "observability": observability,
            "tracing": tracing_enabled(),
        },
    )


async def _boot(service: str) -> str:
    """Everything a worker process needs before its first job, for either queue."""
    validate_bootstrap_env()
    configure_logging()
    # AFTER `configure_logging`, so the handler is added to the logger tree that is
    # actually in use rather than to one a later reconfiguration replaces.
    install_arq_terminal_alerter()
    # The worker has no `create_app`, so bootstrap step 3 happens here instead — and it
    # must, because the worker is the CONSUMER side of the trace. If only the API
    # initialised tracing, every enqueued traceparent would arrive at a process with no
    # provider and the call's trace would end at Redis.
    observability = init_observability(service)
    # Most feed changes are committed HERE — a call settled, a lead extracted, a contact
    # dialled, a gap found — so the worker announces its commits to open browsers (D-774).
    install_change_capture(get_engine())
    # THE WORKER IS WHERE A CALL'S COST IS CONVERTED (`pipeline._meter`), so it is the
    # process that most needs the published rate — an API that never meters a call would
    # be the wrong one to give it to. One line, idempotent, and a worker that did not call
    # it converts at the configured `usd_inr_rate` exactly as it did before this feature
    # existed: `start_config_refresher`'s adoption contract, applied to the FX store.
    start_fx_refresher()
    # THE SAME ADOPTION, FOR THE ATTESTED-PRICE SEAM. `ops/pricing_snapshot` installs the
    # four SYNC readers (`billing/rates.attested_llm_prices`, the LLM credential reader, the
    # dashboard data-use reader and `agents/voice_offer`'s TTS price predicate) over an
    # in-process snapshot and polls it off the job path. The worker is a real consumer of
    # them — `kb_embeddings` gates a batch on `rates.llm_price_is_billable`, `document_ocr`
    # and the distillers price a leg with `rates.llm_inr_per_ktok` — and every one of those
    # readers has a SAFE-LOOKING default when nothing is installed: the operator-attested
    # figure is simply invisible, so a model an operator has attested reads as unpriced and
    # a Cartesia tier reads as not-billable, with nothing raised and nothing logged. A wrong
    # answer arrived at quietly is the failure mode this line closes; `main.py::_startup`
    # already anticipated it ("the worker process ... should call it too").
    start_pricing_refresher()
    # The ops console's settings and sealed keys (PLATFORM-CONFIG §6). Without this the
    # worker ran on .env plus code defaults: every sweep that publishes, checks drift or
    # registers webhooks compared live agents against values the console never reached
    # (WEBHOOK_BASE_URL read as localhost, the in-call model as unset), and every vendor
    # key saved only in the console was invisible to the jobs that call that vendor.
    # Secrets are adopted because the worker is the process that calls vendors. The first
    # read is awaited here, before any job runs, rather than left to the poll: a job that
    # starts on defaults and then flips mid-run is the disagreement this closes.
    await refresh_platform_config(force=True)
    start_config_refresher(with_secrets=True)
    # The published spoken style (D-744), installed before any job publishes an agent and
    # before `startup` queues the platform prompt walk (D-739), so the revision that start
    # computes does not depend on whether the background poll has run yet.
    await refresh_spoken_style()
    # The founder's call words (G-C2), installed before the first post-call job runs
    # its checks, so a fresh worker does not judge its first calls on the file alone.
    await refresh_call_words()
    return observability


#: Where a job's settings pin lives between the two hooks below. Keyed with a leading
#: underscore so it cannot collide with anything a job puts in `ctx`.
_SCOPE_KEY = "_settings_pin"
#: The same, for the published FX rate. A SECOND pin rather than a field of the first,
#: because the two values come from different stores and refresh on different clocks —
#: `Settings` from `platform_settings` on the config sentinel, the rate from
#: `fx_rate_observations` on its own poll — and folding one into the other would mean a
#: config change silently re-resolving the rate, or the reverse.
_FX_SCOPE_KEY = "_fx_pin"


async def on_job_start(ctx: dict[str, Any]) -> None:
    """Pin `Settings` for the life of THIS job (D-101 completes here).

    Requests got this in `create_app`'s middleware; jobs were the half left open, and
    they are the half that runs longest. A post-call pipeline reading `usd_inr_rate`
    when it prices a call and again when it writes the usage row could read a different
    rate each time if a console change landed in between — one call billed at two rates,
    which is a WRONG number in an append-only ledger, not a stale one.

    Entered here rather than wrapped around each job function because arq calls this
    inside the same task that then awaits the function, so the ContextVar set here is
    visible to it — and because a wrapper is a thing 20 job functions have to remember.
    Tasks copy the context at creation, so two jobs running concurrently in one worker
    each get their own pin rather than sharing one.

    The big red switch is deliberately NOT covered by this, and must not be: it is
    `platform_state` read through `core/loadshed`, not a `Settings` field, precisely so
    a halt reaches a dispatch tick already in progress.
    """
    scope = settings_scope()
    scope.__enter__()
    ctx[_SCOPE_KEY] = scope
    # THE RATE IS PINNED THE SAME WAY AND FOR A SHARPER VERSION OF THE SAME REASON. The
    # post-call pipeline fetches an execution (converting its cost) and then writes the
    # usage rows; the FX poll refreshes every 60 seconds underneath. Unpinned, a job that
    # straddled a refresh could convert a call's legs at one rate and re-read another for
    # anything computed later — a call billed at two rates, in an append-only ledger, off
    # by a few paise nobody would ever chase. `fx_scope()` resolves once, INCLUDING the
    # staleness decision, so a job that opened on a fresh rate finishes on it.
    fx = fx_scope()
    fx.__enter__()
    ctx[_FX_SCOPE_KEY] = fx


async def on_job_end(ctx: dict[str, Any]) -> None:
    """Release the pin. Runs even when the job raised — arq calls this either way, which
    is what stops a failed job leaking its pin into whatever the worker runs next."""
    # Innermost first, and each independently: a raising `__exit__` on one must not leak
    # the other into whatever this worker runs next.
    fx = ctx.pop(_FX_SCOPE_KEY, None)
    if fx is not None:
        fx.__exit__(None, None, None)
    scope = ctx.pop(_SCOPE_KEY, None)
    if scope is not None:
        scope.__exit__(None, None, None)


async def shutdown(ctx: dict[str, Any]) -> None:
    log.info("worker_stop")
    # THE POOL TEARDOWN THE `job_completion_wait` COMMENT BELOW ALREADY BUDGETS FOR.
    # It said fifteen seconds of headroom "covers the `on_shutdown` hook, the tracing
    # flush and the pool teardown that all run AFTER the drain" while this hook tore
    # down nothing: arq closes its OWN worker pool, but the three clients a JOB opens
    # are ours — `core/queue._pool` (a job enqueueing another job), `core/redis._client`
    # (load-shed, dedupe, rate limits) and `core/alert_admission._client` (the shared
    # suppression window). All three outlived every drain.
    #
    # Independently and best-effort, in the API's order, for the API's reason: a socket
    # that is already gone is the commonest way each is reached, and none of them may
    # cost the tracing flush that follows.
    # The FX poll first: it is the only one of these that holds a database session, and a
    # poll still running while the pool it borrows from is torn down logs a failure that
    # reads like a real one.
    with suppress(Exception):
        await stop_fx_refresher()
    # And the pricing poll, for the same reason and in the same breath: it holds a session
    # too (`refresh_pricing_snapshot` reads `platform_model_prices`), and it was the one
    # refresher in this fleet with no stop at all — so a worker shutting down cancelled two
    # of its three background polls and left the third reading from a pool going away.
    with suppress(Exception):
        await stop_pricing_refresher()
    with suppress(Exception):
        await stop_config_refresher()
    # Change notes already scheduled by the last commits (D-774), before the client they
    # publish through is closed. Bounded: a note is a hint and may be lost.
    with suppress(Exception):
        await asyncio.wait_for(drain_in_flight(), timeout=LIVE_DRAIN_S)
    with suppress(Exception):
        await close_redis()
    with suppress(Exception):
        await close_queue()
    with suppress(Exception):
        close_admission()
    # Drain the batch processor: a worker stopping mid-pipeline is exactly the trace
    # someone will go looking for.
    shutdown_tracing()


class WorkerSettings:
    functions = FUNCTIONS
    cron_jobs = CRON_JOBS
    # Named rather than left to arq's default so the pair with `BulkWorkerSettings` reads
    # in one place (D-929, `core/queue.queue_for`).
    queue_name = DEFAULT_QUEUE
    # Every cron field above is IST; see `CRON_TIMEZONE`.
    timezone = CRON_TIMEZONE
    redis_settings = redis_settings()
    on_startup = startup
    on_shutdown = shutdown
    # One resolution per job, released even on failure. See `on_job_start`.
    on_job_start = on_job_start
    on_job_end = on_job_end
    max_tries = WORKER_MAX_TRIES
    # Concurrency, from the environment: arq's own default where unset, and below the
    # worker's pool on a small box (`Settings.worker_max_jobs`, DEPLOYMENT §2b).
    max_jobs = get_settings().worker_max_jobs
    # `max_tries` only counts attempts for jobs that ask to be retried. arq 0.28 retries
    # a job for `arq.Retry`, `RetryJob` or `CancelledError` and for NOTHING else — a job
    # that fails by raising anything else is finished on its first attempt, whatever this
    # number says. Every worker that wants the ladder must `raise Retry(defer=...)`; see
    # `apps/workers/outbound_webhooks.py` and `StorageUnavailableError`. Set explicitly
    # rather than left to the default, because the default is what makes the ladder work
    # at all.
    retry_jobs = True
    # Also the ceiling on how long ONE dispatch tick can run: arq cancels at it, and
    # `campaign_dispatch.TICK_LEASE_TTL_S` is sized to outlive this number so a lease
    # cannot expire under a tick that is still dialling. `tests/dispatch_tick_lease_test`
    # pins the relationship — a comment cannot fail a build.
    job_timeout = WORKER_JOB_TIMEOUT_S
    # Keep results long enough for the ARQ-level job-id dedupe window to be useful
    # against duplicate webhooks (BACKEND-PATTERNS §4's cheapest layer).
    keep_result = 3600
    # DRAIN ON SIGTERM RATHER THAN HARD-CANCEL, and until this line existed three
    # documents said we did while the code did the opposite (P6.1).
    #
    # arq selects its signal handler on the TRUTHINESS of this value: `0` — the default,
    # and what this class carried — installs `handle_sig`, which cancels every in-flight
    # job task in the first millisecond of SIGTERM. Any non-zero value installs
    # `handle_sig_wait_for_completion`, which awaits the running tasks and cancels only
    # what is still going at the deadline. So `compose.prod.yml`'s 60-second
    # `stop_grace_period`, `docs/DEPLOYMENT.md` §4b's "in-flight work finishes instead of
    # being killed" and BACKEND-PATTERNS §10's "drain-then-quit shutdown" were all
    # describing a process that had already thrown its work away.
    #
    # WHY 45 AND NOT 60. It has to be strictly UNDER the compose grace, because that
    # grace ends in SIGKILL: a drain window equal to it would be racing the kill and a
    # drain window longer than it would be cancelled by one. Fifteen seconds of headroom
    # covers the `on_shutdown` hook, the tracing flush and the pool teardown that all run
    # AFTER the drain. `tests/worker_reliability_test.py::
    # test_the_drain_window_fits_inside_the_grace_docker_gives_it` pins the relationship
    # by PARSING the compose file rather than trusting this paragraph — the same shape
    # `dispatch_tick_lease_test` uses for `job_timeout < TICK_LEASE_TTL_S`. (This named
    # `tests/worker_drain_test.py`, which does not exist and never did: the check was
    # written into the reliability suite when D-182 widened it from `workers` alone to
    # all three long-lived services, and the reference was left behind. A comment
    # pointing at an absent guard reads exactly like the guard that was promised and
    # never written next door in `auth_email.py` — which is why the file and the test
    # are both named here, so a grep either lands or fails loudly.)
    #
    # WHY NOT `job_timeout` (300). A job that has run for five minutes is not going to
    # finish in the grace window either, and sizing the drain to the slowest possible job
    # would mean every deploy waits for SIGKILL. The `FUNCTIONS` jobs are idempotent and
    # re-queue; what this window is actually FOR is the crons, which do not — a cancelled
    # `apply_retention` requeues, fails its pickup with `job_try > max_tries`, and is gone
    # until tomorrow, which is a legal obligation skipped in silence because a deploy
    # happened at 08:40 IST.
    #
    # NO COUNT HERE, DELIBERATELY. This said "the nine `FUNCTIONS` jobs" and "the six
    # `max_tries=1` crons"; there are ten of the first and two of the second, and
    # `apply_retention` — the example the sentence was BUILT on — has carried a ladder
    # since P6.2. A count in prose is the defect class hard rule 4 names, and the two
    # populations are enumerated where they are declared. Which crons legitimately run
    # with one attempt, and why the next tick is a sufficient retry for each, is asserted
    # rather than counted: `tests/job_registration_test.NO_LADDER_NEEDED` (D-366).
    job_completion_wait = 45


class BulkWorkerSettings:
    """The slow-job worker (D-929): `arq apps.workers.settings.BulkWorkerSettings`.

    Reads only `BULK_QUEUE`, registers only `BULK_FUNCTIONS`, and runs no crons, so the
    jobs in `core/queue.BULK_JOBS` take its slots and never the main worker's. Its
    concurrency is the same `WORKER_MAX_JOBS` setting, which `compose.prod.yml` sets per
    container (`WORKERS_BULK_MAX_JOBS` for this one).

    A separate class, not a subclass of `WorkerSettings`: arq reads a settings class's
    own `__dict__` (`arq.worker.get_kwargs`), so an inherited attribute would silently
    fall back to arq's default. `tests/bulk_queue_test.py` holds every shared attribute
    equal to the main worker's.
    """

    functions = BULK_FUNCTIONS
    queue_name = BULK_QUEUE
    redis_settings = redis_settings()
    on_startup = bulk_startup
    on_shutdown = bulk_shutdown
    on_job_start = on_job_start
    on_job_end = on_job_end
    max_tries = WORKER_MAX_TRIES
    max_jobs = get_settings().worker_max_jobs
    retry_jobs = True
    job_timeout = WORKER_JOB_TIMEOUT_S
    keep_result = 3600
    # A whole job timeout, not the main worker's 45 s: a cancelled bulk job is re-queued
    # with its try spent, so a long walk or document read caught by three deploys was lost
    # with `job_retries_exhausted` only. Nothing here holds a slot a call is waiting for,
    # so the swap may wait (`compose.prod.yml` grace 330 s, tested).
    job_completion_wait = WORKER_JOB_TIMEOUT_S
