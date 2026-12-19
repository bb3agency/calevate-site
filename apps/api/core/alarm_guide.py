"""What an alarm means to a person: a plain headline, who it affects, and what to do.

WHERE EACH PART COMES FROM, AND WHY TWO SOURCES RATHER THAN ONE NEW ONE. "What it means"
and "what to do" are read at send time from `runbooks/alarm-index.md`, the operator's own
document: it ships in the image (`Dockerfile` copies `runbooks/` for D-499),
`scripts/check_alarm_wiring.py` already forces one row per raised code, and any copy of
those two columns kept here would drift from the document an operator is told to trust.
The index has no plain-language headline and no "who is affected" column, and adding them
across 400 rows of a file other work edits would be a rewrite; so those two short fields
live in `ALARM_SUMMARIES` below, for the `page` codes only (the one rung that mails), and
the same gate refuses a `page` code with no summary or a summary for a code that is not a
`page`.

Everything here is OUR text. It is still HTML-escaped by the composer like any value.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Final

from apps.api.core.logging import get_logger

log = get_logger(__name__)

#: `runbooks/alarm-index.md`, resolved from this file: `apps/api/core` -> repo root.
ALARM_INDEX: Final = Path(__file__).resolve().parents[3] / "runbooks" / "alarm-index.md"
_ALARM_HEADING: Final = "## Alarm codes"


@dataclass(frozen=True, slots=True)
class AlarmSummary:
    """Two sentences a non-engineer can act on. `headline` is sentence case, no full stop."""

    headline: str
    affects: str


def _s(headline: str, affects: str) -> AlarmSummary:
    return AlarmSummary(headline=headline, affects=affects)


_BACKUP_AFFECTS: Final = (
    "No client is affected right now. What is at risk is our ability to restore the "
    "database after a failure."
)
_SECRET_AFFECTS: Final = (
    "Every client. The features that need this secret stop rather than run unprotected "
    "until it is restored."
)

#: Keyed by the code exactly as `alert()` receives it, minus any `:Suffix`.
ALARM_SUMMARIES: Final[dict[str, AlarmSummary]] = {
    # --- the voice path ---------------------------------------------------------------
    "engine_error_spike": _s(
        "The voice platform is failing requests",
        "Every client: calls, agent publishes and call reconciliation can all fail until it "
        "recovers.",
    ),
    "engine_dial_hold": _s(
        "Outbound calls are held: the voice platform is not answering",
        "Every client: no campaign, call-back or new-lead call is placed until it answers "
        "again. Nothing is marked failed and no attempt is spent; it resumes by itself.",
    ),
    "engine_switch_paused": _s(
        "The engine switch stopped itself",
        "No client: every agent not moved yet still answers and calls on its old engine. "
        "Resume once the new engine answers, or go back.",
    ),
    "engine_agent_drift_detected": _s(
        "A live agent is running a script we did not publish",
        "One client's callers are hearing a script someone edited outside WHYB Voice.",
    ),
    "voice_call_not_answerable": _s(
        "Calls are hearing a busy line",
        "Every client on our own call service: no call can start until its address is set.",
    ),
    "voice_answer_fallback_used": _s(
        "Calls are being answered by the phone company's fallback",
        "Callers on our own call service hear a short apology or are put through to their "
        "business's phone instead of reaching an agent.",
    ),
    "carrier_balance_critical": _s(
        "Our phone carrier balance is nearly gone",
        "Every client on our own call service: at nothing no call can be placed or answered.",
    ),
    "plivo_call_from_nowhere": _s(
        "A call on our phone account was not placed by us",
        "Possibly every client: someone else may be using our Plivo account and its key, and "
        "the calls are charged to us.",
    ),
    "voice_loop_did_not_answer": _s(
        "Our call service is not picking up",
        "Every client on our own call service: people are connected to silence.",
    ),
    "voice_session_slow": _s(
        "Our call service could not get a call ready in time",
        "Callers on our own call service may hear nothing and be hung up on.",
    ),
    "voice_prompt_mismatch": _s(
        "A call ran on instructions other than the ones we sent",
        "Callers on our own call service may not get a truthful answer about the AI or the "
        "recording.",
    ),
    "voice_provider_failed": _s(
        "Speech, the model or the voice failed during a call",
        "Callers on our own call service may be cut off until that account is working again.",
    ),
    "voice_call_broke": _s(
        "Our own call service could not run a call",
        "The caller heard silence, then their business's phone or a sorry line. If every call "
        "does this, nobody on our own call service reaches an agent.",
    ),
    "supermemory_index_purge_failed": _s(
        "An account erasure is blocked",
        "One client's erasure request: nothing was erased and no certificate was issued.",
    ),
    "engine_inbound_binding_failed": _s(
        "A client's number may not reach its agent",
        "Callers to one client's number may reach the wrong agent, or nothing.",
    ),
    "number_not_moved": _s(
        "A client's number did not move to the other engine",
        "Callers to that one number may reach nobody until it is added to the new engine again.",
    ),
    "inbound_credit_cutover_failed": _s(
        "A credit change did not reach the voice platform",
        "One client: either a paying client's callers are being turned away, or calls are "
        "answered with no credit to pay for them.",
    ),
    "campaign_engine_agent_unavailable": _s(
        "A running campaign is placing no calls",
        "One client: its campaign's own calling agent could not be made, so its list waits.",
    ),
    "inbound_line_hold_failed": _s(
        "An inbound line is taking calls while its agent is held",
        "One client: a line answers calls with no credit to pay for them, or while the healer "
        "holds its agent.",
    ),
    "inbound_truthful_answer_silence_unsupported": _s(
        "An agent without its AI-disclosure rule is still answering calls",
        "Callers to one client's agent may not be told truthfully that it is an AI or that "
        "the call is recorded.",
    ),
    "number_bought_but_not_recorded": _s(
        "A phone number was bought but not recorded",
        "Our account: we are paying for a number that nothing in WHYB Voice points at.",
    ),
    "number_rented_but_unrecorded": _s(
        "We are paying for numbers WHYB Voice does not know about",
        "Our account: monthly rent is going on numbers that serve no client.",
    ),
    "number_recorded_but_not_held": _s(
        "A client's number is missing at the voice platform",
        "One client's inbound calls may be going unanswered.",
    ),
    "ucc_complaint_received": _s(
        "The phone company forwarded a complaint about a client's call",
        "That client's calling stops unless proof is accepted within 7 days, and its papers are "
        "revoked for good if it stays unanswered 15 days after that.",
    ),
    "ucc_complaint_unowned": _s(
        "A complaint names a number no client holds now",
        "Nobody will answer it unless we do, on the carrier's dashboard.",
    ),
    "ucc_proof_rejected": _s(
        "The phone company turned down a complaint's proof",
        "That client's calling stops unless better proof is accepted inside the same 7 days.",
    ),
    "ucc_proof_due_soon": _s(
        "A complaint's proof is due soon and none has been sent",
        "That client's calling stops if the deadline passes, and its papers are revoked for good "
        "15 days later.",
    ),
    "ucc_proof_overdue": _s(
        "A complaint's proof deadline has passed",
        "That client's calling may already be stopped; accepted proof inside 15 days lifts it, "
        "after that its papers are revoked for good.",
    ),
    "ucc_complaints_piling_up": _s(
        "Several people complained about one client's calls",
        "Under TRAI's rules many complaints can get that client's calling suspended.",
    ),
    "carrier_numbers_without_credentials": _s(
        "Clients' numbers are on a phone carrier we no longer hold keys for",
        "Those clients cannot place calls from these numbers, and nothing can give them back.",
    ),
    "plivo_recordings_found": _s(
        "The phone company holds recordings of calls",
        "Callers whose voices may be reachable by anyone with the link.",
    ),
    "engine_ingest_abandoned": _s(
        "A finished call could not be recorded",
        "One call has no record, so its lead, transcript and usage are missing.",
    ),
    "engine_drift_sweep_abandoned": _s(
        "Live agents are no longer being checked",
        "Every client: changes made to a live agent outside WHYB Voice go unnoticed until the "
        "check runs again.",
    ),
    "postcall_pipeline_stalled": _s(
        "Leads from finished calls are late",
        "Every client with recent calls: new leads are not appearing within the two-minute target.",
    ),
    "post_call_abandoned": _s(
        "A finished call was not processed",
        "One call has no lead, no extracted details and no usage record.",
    ),
    "cartesia_call_without_attested_tts_price": _s(
        "Studio voice calls are running without a price",
        "Our margin: these calls record no voice cost, so they look cheaper than they are.",
    ),
    "call_billable_without_cost": _s(
        "A billable call has no cost recorded",
        "Our margin: we were charged for a call we could not meter.",
    ),
    "engine_minute_rate_unattested": _s(
        "Calls are being metered without a per-minute price",
        "Our margin and client usage: the minutes are recorded with no cost.",
    ),
    "engine_publish_refused_unpriced": _s(
        "A client could not publish an agent because calling has no price",
        "One client is blocked from going live until a per-minute price is set.",
    ),
    "recording_source_gone": _s(
        "A call recording was lost before we copied it",
        "One call has its lead and transcript but no recording.",
    ),
    "recording_copy_at_risk": _s(
        "Call recordings will be lost within a week unless saved",
        "The clients whose calls are listed: those calls have no copy of their recording.",
    ),
    "carrier_number_papers_suspended": _s(
        "A client's calls out were stopped after complaints",
        "That client's calls out on its own numbers are held until we clear them.",
    ),
    "engine_dial_setup_refused": _s(
        "Calls can't be placed",
        "Every call through the refused agent or number fails, test calls included, until the "
        "set-up is fixed.",
    ),
    "engine_own_key_failed": _s(
        "A speech, model or voice account of ours failed during calls",
        "Every client on that account. Their calls end early or never get an answer.",
    ),
    "carrier_not_configured": _s(
        "The phone carrier account is not set up",
        "Every client whose calls run on our own call loop. None can be placed.",
    ),
    "voice_worker_not_configured": _s(
        "Our call loop has no address",
        "Every client whose calls run on our own call loop. A call connects to nothing.",
    ),
    "engine_not_chosen": _s(
        "No voice engine is in use",
        "Every client. No call is placed and no agent is published until one is chosen.",
    ),
    "voice_loop_down": _s(
        "Our call loop is not answering",
        "Every client whose calls run on it. Callers get its backup phone or a busy line, and no "
        "call can be placed.",
    ),
    "voice_loop_secret_refused": _s(
        "Our call loop holds the wrong secret",
        "Every client whose calls run on it. Each call is refused as it connects.",
    ),
    "voice_loop_full": _s(
        "Our call loop has no room for another call",
        "Whoever rings next. The calls already on are not affected.",
    ),
    "voice_loop_stood_in": _s(
        "Our own call server takes no calls, so Pipecat Cloud does",
        "Callers are answered. Who rang in the first moments may have waited in silence, and each "
        "minute is paid for there.",
    ),
    "voice_server_certificate": _s(
        "Our call server's certificate runs out soon",
        "Nobody until that day. From then every call to our own loop fails.",
    ),
    "pipecat_cloud_secret_not_synced": _s(
        "Our call loop's secret did not reach Pipecat Cloud",
        "Every client whose calls run on Pipecat Cloud, if the loop holds another secret: each "
        "call is refused as it connects.",
    ),
    "pipecat_cloud_loop_not_restarted": _s(
        "Our call loop was not restarted with its new secret",
        "Every client whose calls run on Pipecat Cloud. Each call is refused until it restarts.",
    ),
    "bolna_keys_not_installed": _s(
        "Our keys did not reach the Bolna account",
        "Calls on Bolna use the previous keys, or Bolna's own at its rates.",
    ),
    "engine_action_call_unnamed": _s(
        "Agents' actions arrive without saying which call they are for",
        "Callers asking not to be called, or to be called back, are told it could not be done.",
    ),
    "engine_agent_settings_drifted": _s(
        "A live agent's settings are wrong and could not be repaired",
        "One client's agent may be able to dial, message or transfer outside our controls.",
    ),
    "engine_actions_unreachable": _s(
        "An agent's in-call actions cannot reach us",
        "Callers to one client's agent cannot opt out, book or be handed over during the call.",
    ),
    "dial_recall_unstopped": _s(
        "Some calls could not be stopped after outbound was halted",
        "Dials already accepted by the voice platform may still ring.",
    ),
    "dial_recall_incomplete": _s(
        "Not every queued call was checked after outbound was halted",
        "More dials may still be queued at the voice platform and could ring.",
    ),
    "dial_recall_impossible": _s(
        "Queued calls could not be recalled after outbound was halted",
        "Dials queued at a voice platform with no key here will still ring.",
    ),
    "dial_recall_abandoned": _s(
        "Recalling queued calls failed after outbound was halted",
        "Dials already accepted by the voice platform were not pulled back and will ring.",
    ),
    "dial_recall_not_queued": _s(
        "Outbound was halted but queued calls were not recalled",
        "Dials already accepted by the voice platform may still ring.",
    ),
    "dnc_recall_undetermined": _s(
        "We cannot confirm calls to a do-not-call number were stopped",
        "A person who asked not to be called may still be called.",
    ),
    "dnc_recall_incomplete": _s(
        "Not every call to a do-not-call number was checked",
        "More calls to a suppressed number may still be queued and could ring.",
    ),
    "dnc_recall_abandoned": _s(
        "Calls to a do-not-call number were not pulled back",
        "Calls already queued to a suppressed number may ring.",
    ),
    "outbound_pool_empty": _s(
        "No outbound lines are available",
        "Every client: no campaign can dial.",
    ),
    "dispatch_tenant_failed": _s(
        "Some clients were skipped by campaign dialling",
        "The named clients' campaigns and call-backs did not dial on this tick.",
    ),
    "campaign_complaint_spike": _s(
        "A campaign was paused after many opt-outs",
        "One client's campaign has stopped dialling.",
    ),
    # --- compliance and consent -------------------------------------------------------
    "retention_below_trai_floor": _s(
        "A retention setting is below the legal minimum",
        "One client: the retention sweep refused to delete their records.",
    ),
    "erasure_requests_overdue": _s(
        "An erasure request is past its deadline",
        "A person's data-deletion request has not been carried out in time.",
    ),
    "processor_erasure_overdue": _s(
        "A sub-processor still holds a caller's recording after erasure",
        "A person whose data we erased still has a copy at a sub-processor after 30 days, "
        "or, where the copy waited for our own recording, after the 90-day recording floor.",
    ),
    "action_audit_unrecorded": _s(
        "An agent action ran without an audit record",
        "One client: the action happened, but the audit trail does not show it.",
    ),
    "tenant_erasure_mark_failed": _s(
        "An account erasure did not complete",
        "One closing client: nothing was erased.",
    ),
    # --- leads, notifications, integrations -------------------------------------------
    "auth_email_exhausted": _s(
        "A sign-in email could not be delivered",
        "Someone cannot sign in, reset a password or accept an invitation.",
    ),
    "email_address_bouncing": _s(
        "Emails to one address are bouncing",
        "Whoever uses that address (an owner, a team member or a billing inbox) stops getting "
        "our emails until it is fixed. Their account screen asks them to check it.",
    ),
    "resend_webhook_not_configured": _s(
        "Resend is sending us email reports and its secret is not saved",
        "Every client: we cannot tell when an owner's email bounces, so it looks delivered.",
    ),
    "whatsapp_webhook_not_configured": _s(
        "Meta is sending us WhatsApp reports and its secret is not saved",
        "Clients with WhatsApp: template verdicts, account warnings and failed messages are not "
        "reaching their screens.",
    ),
    "job_function_not_registered": _s(
        "A background job was dropped",
        "Whatever that job does silently did not happen.",
    ),
    # --- the reliability path ---------------------------------------------------------
    "outbox_dead_letter": _s(
        "Background messages failed after every retry",
        "The side effects they carry (emails, syncs, engine updates) have not happened yet.",
    ),
    "outbox_queue_unreachable": _s(
        "The job queue is unreachable",
        "Background work is waiting. Nothing is lost; it is sent once the queue is back.",
    ),
    "outbox_bulk_consumer_missing": _s(
        "Slow background work is waiting for its worker",
        "Document reads, AI-written copy and account walks wait until the bulk worker is up.",
    ),
    "webhook_event_without_job": _s(
        "A call-platform event was accepted but nothing will act on it",
        "One opt-out, erasure, lead or escalation may need acting on by hand.",
    ),
    "webhook_intake_unavailable": _s(
        "Call events from the voice platform are being refused",
        "Every client: finished calls are not reaching us, and the voice platform turns the "
        "endpoint off after five refusals.",
    ),
    # --- the auto-healer --------------------------------------------------------------
    "agent_line_broken": _s(
        "An agent's calls are failing",
        "One client's callers are being handed to their fallback phone or told the line is "
        "unavailable.",
    ),
    "engine_platform_outage": _s(
        "A voice engine is having an outage",
        "Every client with agents on it: their lines are held and campaigns paused until it "
        "recovers.",
    ),
    "healer_carrier_forward_not_restored": _s(
        "A restored agent's number still rings the backup phone",
        "One client's callers ring the client's own phone instead of the agent.",
    ),
    "carrier_account_disabled": _s(
        "A client's phone-company account was switched off",
        "One client's numbers could not take or place calls; it has been switched back on.",
    ),
    "carrier_account_missing": _s(
        "A client's phone-company account is gone",
        "One client's numbers may have moved to our main account or been deleted with it.",
    ),
    "carrier_hold_record_lost": _s(
        "A held number cannot be given back by itself",
        "One client's callers ring the client's own phone until the number is put back by hand.",
    ),
    "healer_needs_person": _s(
        "The auto-healer needs a person",
        "An incident it could not fix is waiting for an operator.",
    ),
    "healer_overdue": _s(
        "Problems have been open too long",
        "The auto-healer cannot finish them until something else changes; the email says what.",
    ),
    "healer_step_failing": _s(
        "Part of the auto-healer has stopped working",
        "Until it is fixed, incidents, repairs, pages or client notices may not happen.",
    ),
    "healer_line_relapsed": _s(
        "A repaired line broke again",
        "One client's agent is held again and will not be restored automatically.",
    ),
    "healer_line_hold_failed": _s(
        "A broken agent is answering again",
        "One client's callers reach an agent with a broken set-up until the hold is re-applied.",
    ),
    "voice_probe_failed": _s(
        "A Studio voice failed its check on our key",
        "Callers on Studio agents may hear silence; affected agents move to a Clear voice.",
    ),
    "caller_heard_failure_repeat": _s(
        "Callers keep hearing failures on one agent",
        "One client's callers heard silence or a cut-off more than once in the hour.",
    ),
    "voice_domain_failing": _s(
        "Callers hear failures on many agents at once",
        "Every client on that voice, or on our Studio voice key, may be affected.",
    ),
    "voice_switch_failed": _s(
        "An agent could not be moved off a failing voice",
        "One client's callers still reach an agent they cannot hear.",
    ),
    "voice_switch_no_fallback": _s(
        "No backup voice for an agent callers cannot hear",
        "One client's agent stays on its failing voice until someone chooses another.",
    ),
    "voice_switch_breaker": _s(
        "Too many agents' voices failed at once",
        "Several clients may be affected; the healer stopped switching voices.",
    ),
    "voice_switch_relapsed": _s(
        "An agent's voice failed again after it came back",
        "One client's agent stays on its backup voice until someone decides.",
    ),
    "call_objective_fast_burn": _s(
        "Many calls are failing for callers",
        "Calls with silence or cut-offs are far above the objective right now.",
    ),
    "healer_action_breaker": _s(
        "The auto-healer stopped every automatic repair",
        "Too many repairs ran at once; nothing repairs itself until a person looks.",
    ),
    "own_model_tokens_unpriced": _s(
        "Calls ran on a model with no price",
        "Our margin: those calls' model usage is recorded with no cost.",
    ),
    "backup_voice_unpriced": _s(
        "A stand-in voice spoke on calls with no price",
        "Our margin: what it said is recorded with no cost.",
    ),
    # --- money and platform state -----------------------------------------------------
    "razorpay_webhook_unconfigured": _s(
        "Razorpay is sending us payment reports we cannot check",
        "Clients' top-ups: none is credited until the webhook secret is saved. The daily check "
        "finds any payment missed meanwhile.",
    ),
    "razorpay_unknown_tenant": _s(
        "A payment arrived for an account we cannot find",
        "A client has paid and has not been credited.",
    ),
    "razorpay_money_unapplied": _s(
        "A verified payment was not applied",
        "A client's money moved at the payment provider and their wallet did not change.",
    ),
    "topup_attempt_not_recorded": _s(
        "A top-up order was not linked to its record",
        "No money is at risk; the history of one client's top-up is incomplete.",
    ),
    "topup_settlement_silent": _s(
        "Top-up payments are not settling",
        "Clients who pay may not be credited; payment notifications may not be reaching us.",
    ),
    "topup_settlement_sweep_abandoned": _s(
        "The payment settlement check failed",
        "A payment notification that stops arriving would go unnoticed until it runs again.",
    ),
    "razorpay_refund_failed": _s(
        "A refund failed at the payment provider",
        "One client has not received a refund we issued.",
    ),
    "kyc_review_overdue": _s(
        "A client's business verification has waited more than a day for review",
        "Those clients cannot place outbound calls until a reviewer decides; inbound works.",
    ),
    "payment_dispute_opened": _s(
        "A client's bank disputed a payment",
        "That client's outbound calling is paused and the amount is held; inbound still works.",
    ),
    "platform_fee_payment_disputed": _s(
        "A client's bank disputed a platform-fee payment",
        "That client's outbound calling is paused; their calling credit was not touched.",
    ),
    "payment_dispute_action_required": _s(
        "A payment dispute needs evidence",
        "One client's dispute will be lost if no evidence is sent in time.",
    ),
    "razorpay_reconciliation_unexplained": _s(
        "The payment provider holds payments our ledger cannot explain",
        "Client wallets may be missing money, or hold money that does not match.",
    ),
    "auto_recharge_capture_unplaced": _s(
        "An automatic recharge was paid and not credited",
        "One client's wallet is missing a payment, and their automatic recharges are held.",
    ),
    "platform_fee_paid_twice": _s(
        "A platform fee was paid twice",
        "One client has paid money that is not recorded anywhere.",
    ),
    "platform_fee_payment_unmatched": _s(
        "A platform fee payment was not matched",
        "One client has paid and their outbound pause, if any, has not lifted.",
    ),
    "invoice_issue_blocked": _s(
        "Monthly tax invoices are not being issued",
        "Every client's invoice for the month, until the setting it names is filled in.",
    ),
    "ai_platform_brake_tripped": _s(
        "AI help is paused for everyone",
        "Every client's and the admin console's AI assistant. Calls, campaigns and leads are "
        "unaffected.",
    ),
    "ai_provider_degraded": _s(
        "An AI provider is failing",
        "The assistant answers on its standby; lead extraction or search may be delayed.",
    ),
    "platform_secret_unreadable": _s(
        "Stored credentials cannot be decrypted",
        _SECRET_AFFECTS,
    ),
    # --- the host backup chain --------------------------------------------------------
    "basebackup_failed": _s("Tonight's database backup failed", _BACKUP_AFFECTS),
    "base_backup_stale": _s("The latest database backup is too old", _BACKUP_AFFECTS),
    "no_base_backup": _s("There is no usable database backup", _BACKUP_AFFECTS),
    "backup_list_failed": _s("We cannot tell whether a database backup exists", _BACKUP_AFFECTS),
    "backup_list_unparseable": _s("The latest backup's age is unknown", _BACKUP_AFFECTS),
    "archiver_failing": _s("Database changes are not being archived", _BACKUP_AFFECTS),
    "archiver_never_succeeded": _s("Database archiving has never worked", _BACKUP_AFFECTS),
    "archive_stale": _s("Database archiving has fallen behind", _BACKUP_AFFECTS),
    "pg_wal_backlog": _s(
        "Unarchived database changes are piling up",
        "Every client, if it keeps growing: the database stops accepting writes.",
    ),
    "pg_wal_oversize": _s(
        "The database's change log is larger than it should be",
        "Every client, if it keeps growing: the database stops accepting writes.",
    ),
    "wal_chain_broken": _s("The database backup chain has a gap", _BACKUP_AFFECTS),
    "walg_unavailable": _s("The backup tool is missing on the host", _BACKUP_AFFECTS),
    "backup_timer_missing": _s("A backup is not scheduled", _BACKUP_AFFECTS),
    "backup_timer_inactive": _s("A backup timer is switched off", _BACKUP_AFFECTS),
    "backup_timer_not_firing": _s("A backup timer is not running", _BACKUP_AFFECTS),
    "offsite_pgdump_failed": _s("Tonight's offsite database copy failed", _BACKUP_AFFECTS),
    "offsite_dump_shrank": _s(
        "Tonight's offsite database copy is suspiciously small", _BACKUP_AFFECTS
    ),
    "offsite_encrypt_failed": _s(
        "The offsite database copy could not be encrypted", _BACKUP_AFFECTS
    ),
    "offsite_upload_failed": _s("The offsite database copy did not upload", _BACKUP_AFFECTS),
    "offsite_readback_failed": _s("The offsite database copy cannot be read back", _BACKUP_AFFECTS),
    "offsite_digest_mismatch": _s(
        "The offsite database copy does not match what was written", _BACKUP_AFFECTS
    ),
    "alert_delivery_failed": _s(
        "A server alert could not be sent",
        "No client directly; an alarm on the server reached only its log.",
    ),
    "alert_delivery_unconfigured": _s(
        "Server alerts have nowhere to go",
        "No client directly; server alarms reach only the server's log.",
    ),
    # --- schedules and certificates ---------------------------------------------------
    "tls_certificate_expiring": _s(
        "Our HTTPS certificate expires soon",
        "Every client and visitor, once it expires: browsers will refuse the site.",
    ),
    "tls_certificate_unreadable": _s(
        "Our HTTPS certificate cannot be read",
        "Possibly every client and visitor: the site may be down or unreachable.",
    ),
    "kb_embed_width_mismatch": _s(
        "Knowledge search indexing is stopped",
        "New knowledge-base content is not becoming searchable for any client.",
    ),
    "caller_embed_width_mismatch": _s(
        "Call and lead search indexing is stopped",
        "Recent calls and leads stay keyword-searchable only, for every client.",
    ),
    "caller_subject_key_unreachable": _s(
        "Some caller data can no longer be found for erasure",
        "A deletion request for those callers would miss rows and report zero.",
    ),
    # --- refusals that alarm because they are 5xx -------------------------------------
    "payment_order_amount_mismatch": _s(
        "A payment amount does not match our order",
        "One client's payment and our records disagree.",
    ),
    "refund_amount_mismatch": _s(
        "A refund amount does not match our records",
        "One client's refund and our records disagree.",
    ),
    "platform_kek_unusable": _s("The platform encryption key cannot be used", _SECRET_AFFECTS),
    "engine_intake_kek_unusable": _s(
        "Call events from the voice platform cannot be verified",
        "Every client: call events are refused and webhook secrets cannot be stored.",
    ),
    "carrier_signing_unavailable": _s(
        "Plivo's calls cannot be verified",
        "Every client on Plivo: no call is answered until the workers keep the token again.",
    ),
    "platform_secret_corrupt": _s("A stored secret is corrupt", _SECRET_AFFECTS),
    "platform_secret_unwrappable": _s("A stored secret cannot be unlocked", _SECRET_AFFECTS),
    "engine_compliance_floor_absent": _s(
        "A call was refused because it had no AI-disclosure rule",
        "One client's dial was blocked; nothing rang.",
    ),
    "audit_chain_not_configured": _s(
        "The audit trail cannot be signed",
        "Every client: actions that need a signed audit record are stopped.",
    ),
    "copilot_proposals_not_configured": _s(
        "The assistant cannot make changes",
        "Every client and operator: the assistant can answer but cannot act.",
    ),
    "idempotency_not_configured": _s(
        "Retry-safe actions are stopped",
        "Every client: payments, dials and other retry-safe writes are refused.",
    ),
    "impersonation_not_configured": _s(
        "Support cannot view client accounts",
        "Operators cannot open or use a view-as session.",
    ),
}


def base_code(code: str) -> str:
    """`unhandled_exception:IntegrityError` -> `unhandled_exception`."""
    return code.split(":", 1)[0]


@dataclass(frozen=True, slots=True)
class IndexRow:
    """One row of `runbooks/alarm-index.md`, cell text as written (markdown inline)."""

    meaning: str
    what_to_do: str


def _cells(row: str) -> list[str]:
    """Split a markdown table row on `|`, ignoring `\\|` and pipes inside backticks."""
    cells: list[str] = []
    current: list[str] = []
    in_code = False
    index = 0
    while index < len(row):
        char = row[index]
        if char == "\\" and index + 1 < len(row) and row[index + 1] == "|":
            current.append("|")
            index += 2
            continue
        if char == "`":
            in_code = not in_code
        if char == "|" and not in_code:
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        index += 1
    cells.append("".join(current).strip())
    return cells[1:-1] if len(cells) >= 2 else cells


_ROW_CODE = re.compile(r"^`([a-z][a-z0-9_]*)`$")


@lru_cache(maxsize=1)
def _index() -> dict[str, IndexRow]:
    try:
        text = ALARM_INDEX.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:  # ValueError: a file that is not valid UTF-8
        # The mail still goes, without these two sections: an alarm must not wait on a doc.
        log.warning("alarm_index_unreadable", extra={"error": type(exc).__name__})
        return {}
    start = text.find(_ALARM_HEADING)
    section = text[start:] if start >= 0 else ""
    end = section.find("\n## ", len(_ALARM_HEADING))
    section = section if end < 0 else section[:end]
    rows: dict[str, IndexRow] = {}
    for line in section.splitlines():
        if not line.startswith("| `"):
            continue
        cells = _cells(line)
        match = _ROW_CODE.match(cells[0]) if cells else None
        if match is None or len(cells) < 4:
            continue
        rows[match.group(1)] = IndexRow(
            meaning=cells[3], what_to_do=cells[4] if len(cells) > 4 else ""
        )
    return rows


def index_row(code: str) -> IndexRow | None:
    return _index().get(base_code(code))


def summary_for(code: str) -> AlarmSummary | None:
    return ALARM_SUMMARIES.get(base_code(code))


def headline_for(code: str) -> str:
    """The summary's headline; for a code with none, a neutral line that names the code."""
    summary = summary_for(code)
    return summary.headline if summary is not None else f"Alarm {base_code(code)} fired"


__all__ = [
    "ALARM_INDEX",
    "ALARM_SUMMARIES",
    "AlarmSummary",
    "IndexRow",
    "base_code",
    "headline_for",
    "index_row",
    "summary_for",
]
