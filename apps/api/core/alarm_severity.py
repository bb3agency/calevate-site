"""How loud each alarm is — the one thing `alert()` never asked (D-591).

WHY THIS FILE EXISTS. `core/alerting.py` had good delivery machinery and no sense of
proportion: every code was mailed, so an evening of four ordinary deploys, one browser
extension and one already-diagnosed FX outage put thirty-odd messages in the founder's
inbox beside the single one that mattered (`kb_detach_failed`'s family — an operational
failure worth reading). Their instruction was exact: *"I need to see about failures in
admin panel only. I want high priority things only through mail."*

The defect was never the throttling. `ALERT_REPEAT_INTERVAL_S` and the token bucket both
work; they bound HOW OFTEN a code is sent and had nothing to say about WHETHER it should
be. An inbox where `signal_received` on a deploy looks identical to `razorpay_money_
unapplied` is an inbox nobody reads, which is the same outage as no alerting at all.

THE VOCABULARY IS THREE RUNGS, and each is defined by what the reader is expected to DO
rather than by how bad it sounds — a severity nobody can act on differently is a label,
not a routing decision:

* **`page`** — *wake a human now.* Money moved and did not land, a statutory or TRAI
  deadline is breached, data is unrecoverable or unreachable, a credential is unusable, or
  a whole client (or the whole platform) has stopped working. **This rung, and only this
  rung, sends email.** There is one operator and no incident console, so the test for
  membership is literally "would Sri want the phone to buzz at 3am for this".
* **`attention`** — *an operator should look at this today.* A real failure, bounded: one
  call, one client, one sweep, one retryable leg. It is recorded, it is on
  `/admin/ops/alerts`, and it is not mailed. This is where the overwhelming majority of
  genuine failures live, and calling it "low priority" would be wrong — it is the rung the
  founder asked to see *in the admin panel*.
* **`record`** — *expected, or somebody else's noise.* A normal deploy's SIGTERM, a
  visitor's browser extension tripping CSP, an unauthenticated stranger posting a bad
  signature, a caveat on another alarm's count. It still gets a row, because "how often
  does this actually happen" is a question worth being able to answer, and because an
  absent trail is how a code quietly becomes a lie.

THE DEFAULT IS `page`, AND THAT IS THE SAFE DIRECTION — fail loud, not closed. An
unclassified code is one somebody has just added, and the two possible mistakes are not
symmetric: a new alarm mailed when it should not have been costs one message and a
one-line diff, while a new alarm silently demoted to a console row nobody has learned to
watch costs the outage it was written for. `scripts/check_alarm_wiring.py` makes the
default unreachable in a green tree — every raised code must have an entry here AND the
same word in its `runbooks/alarm-index.md` row — so the fallback is a backstop for the
window between someone writing `alert("CORE_LOGIC", "new_thing")` and CI telling them.

THIS MAPPING IS THE SOURCE OF TRUTH AND THE INDEX CHECKS AGAINST IT, not the other way
round. `alert()` reads it on the SIGTERM path and inside voice-runtime's 500ms ack budget,
so it has to be a dict lookup in a loaded module; parsing a markdown table there is not
available at any price. The index still has the column, because the operator reading it at
3am needs to know whether silence means "nothing is wrong" or "it did not mail" — and the
guard fails the build when the two disagree, so the document cannot drift into a
comfortable lie.
"""

from __future__ import annotations

from typing import Literal, get_args

#: Ordered loudest-first, which is the order every reader wants and the order
#: `/admin/ops/alerts` sorts by.
Severity = Literal["page", "attention", "record"]

SEVERITIES: tuple[Severity, ...] = get_args(Severity)

#: What an unclassified code gets. See the module docstring: loud, not closed.
DEFAULT_SEVERITY: Severity = "page"

#: The one rung that leaves the building. A frozenset rather than an `== "page"` in
#: `alerting._dispatch`, so "which severities mail" is one fact with one name that a test
#: can assert and a future rung (an SMS tier, say) does not have to hunt for.
EMAILED_SEVERITIES: frozenset[Severity] = frozenset({"page"})

#: Every alarm code this platform can raise, and how loud it is.
#:
#: The contested entries carry their reason inline. The uncontested ones do not, because a
#: comment restating "outbox_dead_letter is serious" is noise — the runbook row is the
#: place that explains what a code means, and this file's only job is the routing verdict.
ALARM_SEVERITY: dict[str, Severity] = {
    # ── `_unusable_hmac_key`'s four callers (core/settings.py). A signing key that cannot
    # be resolved does not degrade a feature, it STOPS one — and the audit chain is the
    # one whose absence is a compliance fact rather than an inconvenience: no tamper-proof
    # record is being written while it is down. All four page.
    "audit_chain_not_configured": "page",
    "idempotency_not_configured": "page",
    "copilot_proposals_not_configured": "page",
    "impersonation_not_configured": "page",
    # ── The four the widened scan surfaced last, all real single codes.
    # HARD RULE 5, AND IT PAGES. `require_call_compliance_floor` refuses a dial that would
    # place a call with NO truthful-answer rule on it. Reaching this means the invariant
    # that "no column, config row or client-authored script can withdraw it" has nowhere
    # to live for that dial — the same class as the drift codes above, not a config nit.
    "engine_compliance_floor_absent": "page",
    # voice-runtime's own refusals. `attention`: the ack path shed a webhook, which the
    # poller reconciles (TRD §5 makes the poller the truth and the webhook
    # a hint) — but a RUN of them is the queue being down, which is what the board shows.
    "webhook_claim_unavailable": "attention",
    "body_read_timeout": "record",
    # ══ THE `ProblemError` CLASS, WHICH THE FIRST PASS OF THIS FILE MISSED ENTIRELY ══
    #
    # `core/errors.py` turns EVERY 5xx `ProblemError` into an alarm — its handler calls
    # `alert(exc.failure_stage, exc.code, ...)` and `failure_stage` DEFAULTS to
    # `ROUTE_HANDLER`. So a refusal raised with `kind="transient"` and no `failure_stage=`
    # argument is an emailing alarm that looks like ordinary error handling at the call
    # site, and `check_alarm_wiring`'s shape-3 scan only saw the ones that name the stage
    # explicitly. 44 codes were in that blind spot, unclassified and therefore `page` by
    # the fail-loud default.
    #
    # **THE FOUR THAT WERE ACTIVELY MAILING THE FOUNDER ARE THE POINT.** `rate_limited`
    # fires on every throttled request, `too_many_attempts` on every throttled login,
    # `service_load_shed` and `platform_maintenance` on every shed request — the highest
    # -volume refusals in the product, each one an email. That is a self-inflicted denial
    # of service on the one inbox that has to stay readable, and it is why "only high
    # priority by mail" could not be delivered by classifying the `alert()` call sites
    # alone.
    #
    # ── record: a REFUSAL WORKING AS DESIGNED. The caller was told, correctly, and there
    # is nothing for an operator to do. A wall of these on the console is a signal
    # (someone is hammering us); one of them is not.
    "rate_limited": "record",
    "test_chat_not_answered": "record",
    # An account spent its day of API-placed calls (D-1047): the budget working.
    "api_daily_call_budget": "record",
    # The limiter could not reach Redis on a spend or bulk route and refused rather than let
    # it through. The outage itself shows on `/healthz/ready` as `redis_down`.
    "rate_limit_unavailable": "record",
    "too_many_live_streams": "record",
    "too_many_attempts": "record",
    "resend_too_soon": "record",
    "service_load_shed": "record",
    "signup_load_shed": "record",
    "platform_maintenance": "record",
    "signup_disabled": "record",
    "signup_unavailable": "record",
    # An unauthenticated endpoint, so ANY party can raise this by POSTing a provider name
    # we are not on — which is exactly why it is not `attention`. The refusal already
    # worked (404, the run untouched); classifying it higher would hand an outsider a
    # switch that rings an operator, and a prober walking the five provider names would
    # hold it down.
    "kyc_webhook_wrong_provider": "record",
    # The other two refusals on that endpoint that fire BEFORE the signature is checked,
    # and so carry the same reasoning: an outsider chooses how often they happen.
    # `bad_signature` is the security-relevant one and is still `record` for exactly that
    # reason — per-event paging on an unauthenticated route lets the forger ring the
    # operator at will. A BURST is the real signal, and a burst is a question for the
    # alert stream, not for one delivery's severity.
    "kyc_webhook_bad_signature": "record",
    "kyc_webhook_unconfigured": "record",
    "ai_paused_platform_wide": "record",
    "admin_ai_paused_platform_wide": "record",
    "meta_lead_retrieval_deferred": "record",
    "copilot_interrupted": "record",
    "copilot_timed_out": "record",
    "copilot_confirm_unavailable": "record",
    "copilot_uploads_unavailable": "record",
    # A config problem (no Gemini leg) that silently stops every agent's judgement: someone
    # should look, but no call is affected.
    "caller_help_unavailable": "attention",
    # Expected while one request computes the board; the operator just retries.
    "client_health_computing": "record",
    # An operator archived or deleted a client's campaign and the client could not be told.
    "campaign_notice_exhausted": "attention",
    "campaign_notice_no_channel": "attention",
    "campaign_notice_tenant_missing": "attention",
    "campaign_notice_unknown_event": "attention",
    # The webhook breaker (D-1049): a sweep that missed accounts, a pause nobody was told of,
    # and the events feed's 30-day sweep falling behind.
    "webhook_breaker_incomplete": "attention",
    "endpoint_paused_notice_exhausted": "attention",
    "endpoint_paused_notice_no_channel": "attention",
    "integration_events_sweep_incomplete": "attention",
    "copilot_attachments_unavailable": "record",
    "copilot_pdf_unavailable": "record",
    "recording_unavailable": "record",
    "delivery_body_unavailable": "record",
    # A client's voice sample refused because the daily counter could not be read (D-843):
    # Redis down, which its own alarms already page; the refusal itself needs nobody.
    "voice_preview_unavailable": "record",
    "qa_report_unreadable": "record",
    "kb_upload_unavailable": "record",
    "calendar_oauth_failed": "record",
    "sheets_oauth_failed": "record",
    # D-703: Google did not answer a sign-in's code exchange; the person tries again.
    "google_unreachable": "record",
    "config_key_vanished": "record",
    # The FAKE engine's own refusals. They cannot fire in production at all — the fake is
    # the test double — and classifying them keeps the registry exhaustive rather than
    # carrying an exemption nobody would revisit.
    "engine_agent_missing": "record",
    #
    # ── attention: SOMETHING IS MISCONFIGURED OR A VENDOR IS MISBEHAVING. Nobody is
    # woken, and the operator sees it on the board next time they look, which is the
    # right latency for "a capability is off" — it was already off yesterday.
    "kb_detach_failed": "attention",
    # A mistake marked fixed came back on a real call (D-949). Our platform rule did not
    # hold; the call itself already happened, so this is work, not an outage.
    "call_mistake_back": "attention",
    # A mistake no fix was ever recorded for showed on an account for the first time
    # (D-970). The client is told our team has been told; this is how that stays true.
    "call_mistake_new": "attention",
    # D-985: the healer could not fix a mistake in a script. One agent's quality, not an
    # outage: work, never a page.
    "call_mistake_fix_needs_person": "attention",
    # D-1089: a speech-habit block in one agent's call rules did not hold and was put back.
    # One agent's quality, already reverted: work, never a page.
    "speech_habit_fix_rolled_back": "attention",
    # D-1089: the hourly speech-habit sweep failed every try. No agent's calls changed;
    # habits wait for the next hour: work, not an outage.
    "speech_habit_sweep_abandoned": "attention",
    # D-1034: Pip's background rewrite of a client's company training failed its grounding
    # review or would not fit the box. The previous training stays live: work, not an outage.
    "company_training_not_saved": "attention",
    # D-985: a real call showed a mistake and the healer opened its fix. Expected and
    # handled without anyone; the incident is the record.
    "call_mistake_seen": "record",
    # A client's knowledge upload has failed to publish for hours and is still being retried.
    "kb_ingest_stuck": "attention",
    "engine_capability_absent": "attention",
    "engine_not_configured": "attention",
    # A number cannot be sold until an operator attests its monthly price (hard rule 7),
    # so this is a sale stopped on a task only we can clear. `attention` and not `page`:
    # nothing in flight breaks, no call is mis-metered, and the client is told plainly.
    # Bounded per number and not reachable by an outsider, unlike the refusal above.
    "number_price_not_attested": "attention",
    # These two fire only AFTER `verify_webhook` has passed, which is what separates them
    # from the three `record` entries on the same route: the delivery is genuinely from
    # the provider we configured. So the payload we could not parse, or the run reference
    # we do not hold, is a real disagreement with that vendor's contract — a client is
    # stuck mid-verification and no outsider can manufacture it.
    "kyc_webhook_unreadable_payload": "attention",
    "kyc_webhook_unknown_reference": "attention",
    # Same class: post-signature, so it is the configured provider reporting on a run that
    # outlived its window. Nobody was verified and the client can start another run, but a
    # burst of them on old references is a signing-secret question.
    "kyc_webhook_expired_run": "attention",
    "engine_number_not_linked": "attention",
    "engine_number_purchase_unusable": "attention",
    "engine_publish_not_applied": "attention",
    # An operator recording a model band while the engine returned only part of its model
    # list: the record is refused, and nothing a client runs is affected.
    "engine_catalogue_incomplete": "attention",
    "number_provisioning_not_configured": "attention",
    "number_resale_not_authorized": "attention",
    "payments_not_configured": "attention",
    # A DIAL WE COULD NOT CONFIRM — the call may or may not have been placed, so it is
    # not "nothing happened". `attention` rather than `page` for `unhandled_exception`'s
    # reason: one is a blip the poller reconciles, and a run of them is an outage that
    # the engine codes above are already paging for.
    "dial_unconfirmed": "attention",
    # The generic 500 body. Same argument as `unhandled_exception`, which this file
    # already classifies `attention`: a real outage is a WALL of these, legible on a
    # board and illegible in an inbox.
    "internal_error": "attention",
    #
    # ── page: MONEY THAT DOES NOT RECONCILE, OR CREDENTIALS THE PLATFORM CANNOT READ.
    # The payment pair is the same argument `razorpay_money_unapplied` gets: a figure the
    # provider and our ledger disagree about is money owed to somebody, and it cannot be
    # corrected in place (hard rule 4).
    "payment_order_amount_mismatch": "page",
    "refund_amount_mismatch": "page",
    # Not every payment code pages: these are the provider being unreachable or refusing,
    # which is a retry and a client who sees an honest failure, not money in limbo.
    "payment_provider_unreachable": "attention",
    "payment_provider_rejected": "attention",
    "payment_provider_server_error": "attention",
    "payment_order_unreadable": "attention",
    "payment_provider_unreadable": "attention",
    "refund_rejected": "attention",
    "refund_unreadable": "attention",
    "refund_outcome_unknown": "attention",
    # A SECRET THE PLATFORM CANNOT UNWRAP is every BYOK leg down at once and no way to
    # publish, dial or extract until a human restores the key. `platform_secret_unreadable`
    # already pages; these are the same failure one layer down.
    "platform_kek_unusable": "page",
    "platform_secret_corrupt": "page",
    "platform_secret_unwrappable": "page",
    # ── The voice path ────────────────────────────────────────────────────────
    # A FLEET-WIDE vendor outage: dials, publishes and the poller are all down at once.
    "engine_error_spike": "page",
    # Every outbound dial on the platform is held until the voice platform answers again.
    "engine_dial_hold": "page",
    # One dial refused while that hold is on; the hold itself is the page.
    "engine_outage_hold": "record",
    # Its own index row says "individually routine; it feeds `engine_error_spike`" — so
    # the spike is the alarm and this is the input. Mailing both means mailing the same
    # outage ten times before the one that means something arrives.
    "engine_unreachable": "record",
    # A save kept while the engine did not answer, its put-live queued (`engine/answering`).
    # The outage seen from one button; `engine_dial_hold` is the page for the outage.
    "saved_goes_live_later": "record",
    # A client's own provider (their CRM, payment or messaging account) did not answer an
    # owner's request; the owner is told to try again in a minute and nothing changed.
    # Someone else's outage, with nothing for us to do.
    "integration_unreachable": "record",
    "engine_rejected": "attention",
    "engine_rate_limited": "attention",
    "engine_bad_response": "attention",
    "engine_live_call_slow": "attention",
    # A ThinnestAI agent config that did not state `byok` was refused before it was sent:
    # left unstated it would follow a switched-on workspace onto our voice key.
    "engine_agent_byok_unstated": "attention",
    # An agent's test failed a rule the platform owns (D-823): one agent, one run, and the
    # owner was told we are fixing it, so somebody looks today.
    "agent_test_platform_rule_failed": "attention",
    # The "Improve my agent" job crashed; the owner was told it is on our side.
    "agent_test_improve_crashed": "attention",
    # ThinnestAI (D-678). A paged list stopped short, so a publish was refused rather than
    # risk a second live agent, or a knowledge read could not be completed. Retryable and
    # nobody's line is down.
    "engine_listing_incomplete": "attention",
    # ThinnestAI could not index approved knowledge; the agent keeps answering from what it
    # already had, so it is somebody's next task rather than an outage.
    "engine_kb_ingest_failed": "attention",
    "engine_kb_part_failed": "attention",
    "engine_facts_replace_failed": "attention",
    # HARD RULE 5. A live agent running a script we did not publish is an agent whose
    # AI-disclosure and recording-notice lines are not ours — the invariant that "no
    # column, config row or client-authored script can withdraw it" is exactly what has
    # been withdrawn. Not a config nit.
    "engine_agent_drift_detected": "page",
    # A client's number answers nobody. Their whole inbound product is off.
    "engine_inbound_binding_failed": "page",
    "agent_published_answering_no_number": "attention",
    # Money AND service: a client out of credit keeps taking calls nothing can bill, or a
    # client who has just paid stays refused.
    "inbound_credit_cutover_failed": "page",
    # The same money-and-service failure on one inbound line (D-997) put live while its
    # agent is held: the line takes calls nobody is paying for.
    "inbound_line_hold_failed": "page",
    # A line or campaign left on its previous config while its agent's change went out:
    # after a notice switch, its calls may say a notice that is off or miss one that is on.
    "holder_republish_failed": "attention",
    # An engine switch stopped itself because the new engine does not answer (D-1097). Every
    # agent not moved still works on its old engine; a person resumes or goes back.
    "engine_switch_paused": "page",
    # Callers of one number still on a moved agent's old engine hear its previous script.
    "left_engine_agent_not_refreshed": "attention",
    # An agent's own engine agent the adoption job could not hand over (D-1019): its legacy
    # paths keep working, so an operator acts on it during the day.
    "agent_engine_agent_held": "attention",
    # A running campaign whose own engine agent cannot be made places no calls (D-1003): a
    # client's outbound work has stopped while its screen says running.
    "campaign_engine_agent_unavailable": "page",
    # A standing statement about this deployment's engine rather than an event. It is the
    # same sentence every time and it will never stop being true until the engine changes.
    "inbound_cutover_unsupported": "record",
    # Hard rule 5 again, at its sharpest: an agent PROVEN to be running a prompt we did
    # not write cannot be taken off the air. The last enforcement step has failed.
    "inbound_truthful_answer_silence_unsupported": "page",
    # The expected tail after an offboarding: somebody is still ringing a withdrawn
    # number. Nothing is broken and nothing can be done.
    "engine_agent_route_withdrawn": "record",
    "number_bought_but_not_recorded": "page",
    "number_rented_but_unrecorded": "page",
    "number_recorded_but_not_held": "page",
    # Clients' numbers on a carrier whose keys were removed: their dials fail until restored.
    "carrier_numbers_without_credentials": "page",
    # Money, but a CATALOGUE gap rather than a movement: the recurring cost is unpriced
    # until somebody fills it in, and no client is debited wrongly in the meantime.
    "number_rental_price_missing": "attention",
    "number_rentals_incomplete": "attention",
    "number_purchase_month_unmetered": "attention",
    "number_rental_renewals_unrecorded": "attention",
    # A cost-floor input or a lapsing credit lot left for the next run (D-840): bounded,
    # nothing billed wrongly meanwhile.
    "cost_floor_input_unattested": "attention",
    "credit_expiry_incomplete": "attention",
    # The hourly sweep ran out of time before every account; the next run resumes after the
    # last one reached, so lapsed credit stays spendable an hour longer at most per pass.
    "credit_expiry_truncated": "attention",
    # A maintenance window's pause or restore walk ran out of budget; the restore still owed
    # is kept with its cursor and the next tick resumes it.
    "maintenance_walk_truncated": "attention",
    # The nightly API activity sweep missed some accounts; their rows past 30 days wait for
    # a later night, which is late retention, not lost data.
    "api_requests_sweep_incomplete": "attention",
    # An opted-in owner's daily summary reached no channel after every retry (D-944). The
    # dashboard still holds every figure.
    "owner_digest_incomplete": "attention",
    # The warning before credit lapses could not be promised or had no address (D-840).
    "credit_lapse_notice_promise_failed": "attention",
    "credit_lapse_notice_no_billing_email": "attention",
    "engine_agent_unmapped": "attention",
    # Our own call loop (D-1097). The first two mean callers are hearing nothing or a busy tone
    # now; a call on the wrong instructions may not be able to say it is an AI (hard rule 5).
    "voice_call_not_answerable": "page",
    "voice_loop_did_not_answer": "page",
    "voice_prompt_mismatch": "page",
    "voice_provider_failed": "page",
    "voice_session_slow": "page",
    "voice_caller_not_let_go": "attention",
    "voice_call_refused": "attention",
    "voice_report_lost": "attention",
    "voice_loop_lost_call": "attention",
    "voice_phoned_unnoted": "attention",
    "voice_recording_lost": "attention",
    "voice_calls_not_settled": "attention",
    # The call has NO ROW: no lead, no transcript, no usage event. Unrecoverable.
    "engine_ingest_abandoned": "page",
    # Every client's live agent is unwatched, so hard rule 5's "verified against the
    # engine on every drift sweep" has stopped being true platform-wide.
    "engine_drift_sweep_abandoned": "page",
    "engine_kb_drift_detected": "attention",
    "kb_drift_sweep_abandoned": "attention",
    # The alarm `core/alerting.py`'s own docstring names as "the alarm the whole system
    # exists to raise".
    "postcall_pipeline_stalled": "page",
    # Calls still without a reading after every automatic re-read (D-841): the call and
    # its lead stand, only the reading is missing, so the console.
    "extraction_reread_exhausted": "attention",
    # A dial the vendor accepted whose own row could not be stamped or linked (D-841): the
    # call is ringing and was not dialled again, the row is reaped like any unconfirmed one.
    "dial_bookkeeping_failed": "attention",
    # One call with no lead, no extraction and no usage event — the thing the client pays
    # for, gone, with no retry left. Rare and terminal, which is what earns the rung.
    "post_call_abandoned": "page",
    "recording_copy_failed": "attention",
    # Connected calls with no recording copy while the voice platform still holds its own
    # (D-805): recoverable today, so the console. Within a week of the platform deleting
    # it, the audio is days from gone against our 90-day floor, which is the page rung.
    "recording_copy_missing": "attention",
    "recording_copy_at_risk": "page",
    # Hard rule 7: a call metered with no attested price for the voice it spoke.
    "cartesia_call_without_attested_tts_price": "page",
    # The same failure on an engine priced by attested minute (D-678): minutes metered
    # with no cost.
    "engine_minute_rate_unattested": "page",
    # A client could not go live because the engine minute is unpriced: one operator action.
    "engine_publish_refused_unpriced": "page",
    # A call on an engine voice band that is not on sale (D-681): billed at the Clear rung.
    "engine_rate_key_not_sold": "attention",
    "call_billable_without_cost": "page",
    "calls_never_finished": "attention",
    # Bookkeeping caveats on another alarm's number ("this count is a FLOOR"), not
    # findings of their own.
    "outstanding_probe_incomplete": "record",
    "outstanding_probe_budget_exhausted": "record",
    "call_duration_negative": "attention",
    "reconciliation_fetch_failed": "record",
    "reconciliation_probe_incomplete": "record",
    "reconciliation_listing_incomplete": "attention",
    "reconciliation_workspace_unreadable": "attention",
    # D-678: the vendor switched an agent's webhook endpoint off and the sweep put it back;
    # deliveries in the gap were lost (the call list settles them, without transcripts
    # for inbound calls). One agent, bounded, recovered: attention.
    "engine_webhook_reenabled": "attention",
    "engine_webhook_redelivery_failed": "attention",
    "engine_webhook_sweep_incomplete": "attention",
    # The endpoint is on and delivering what it holds; the vendor cannot save the newer
    # events. Nothing is lost for call results, and the fix is theirs: attention, once a day.
    "engine_webhook_events_pending": "attention",
    # D-691, a `contact.opted_out` the vendor reported and we could not file. The vendor's
    # own workspace list still refuses the number, so nobody is rung meanwhile: attention.
    "engine_optout_abandoned": "attention",
    # D-691, numbers rented in ThinnestAI's console. Each is one number or one workspace
    # application, recoverable by an operator in the day; none moves money by itself.
    "engine_number_attachment_failed": "attention",
    "engine_number_attachment_repaired": "attention",
    "engine_number_unrecorded": "attention",
    "engine_number_missing_at_vendor": "attention",
    # D-697, the shared free-trial number. A failed lend refuses one test call (the client
    # is told to try again); a trial number recorded to a client is left alone by the sweep.
    "trial_line_lend_failed": "attention",
    # Both are recorded only: `trial_line_lend_failed` and `engine_dial_setup_refused`
    # already raise the alarm for the same failure.
    "engine_agent_phone_not_held": "record",
    "engine_agent_not_answering": "record",
    "trial_call_not_placed": "record",
    "trial_number_recorded_to_client": "attention",
    "engine_business_details_lapsed": "attention",
    # D-691, a person-level write the client's own workspace did not take. Our own list and
    # erasure already did their part; the remaining copy is one task for an operator.
    "engine_dnc_push_failed": "attention",
    "engine_dnc_remove_failed": "attention",
    "engine_contact_erasure_failed": "attention",
    # D-922. An erased account's data at the platform is not all deleted yet; the erasure task
    # stays open and the nightly sweep asks again, so one operator task rather than a page.
    "engine_tenant_erasure_failed": "attention",
    # D-798. The platform's copy of some calls is still held past a retention period or an
    # erasure; the nightly backstop asks again, so one operator task rather than a page.
    "engine_call_content_delete_failed": "attention",
    # D-798. A workspace kept calls for another number of days: set back (attention), or it
    # could not be set and the platform may keep a client's calls past its policy (page).
    "engine_workspace_retention_repaired": "attention",
    "engine_workspace_retention_drift": "page",
    # D-693, each client's own ThinnestAI customer workspace. A client without one cannot
    # publish or buy a number, which is one client and recoverable in the day by an operator
    # (a plan upgrade, a retry): attention, never a page. A workspace left holding rented
    # numbers after an offboarding is money leaking monthly, still one operator task.
    "engine_workspace_plan_limit": "attention",
    # A7-06. A client's own workspace held another calls-at-once cap than ours; the daily
    # sweep set it back, so one operator question (who changed it), never a page.
    "engine_call_lines_drift": "attention",
    "engine_workspace_provisioning_failed": "attention",
    "engine_workspace_offboarding_failed": "attention",
    # D-860. A held number not released before its renewal costs us one month's rent; the
    # margin is a day of hourly retries, so an operator acts in the day. A hold email not
    # delivered leaves a date on the client's Phone numbers page unannounced.
    "number_hold_unsettled": "attention",
    "number_holds_truncated": "attention",
    "number_hold_notice_undelivered": "attention",
    "engine_business_details_submit_failed": "attention",
    "engine_agent_retire_failed": "attention",
    # Nothing is lost while the agent stands; its call has not reached us.
    "engine_agent_calls_not_kept": "attention",
    # D-859. A paying client's agent left in our developer workspace keeps working there, so
    # nothing a caller hears is broken: attention. The plan's agent allowance refusing a new
    # agent stops a client getting an agent ready, which an operator lifts in the day.
    "agent_move_held": "attention",
    "agent_move_failed": "attention",
    "agent_move_sweep_failed": "attention",
    "engine_agent_allowance_used": "attention",
    # Money taken back from an account that has paid: a human decision, made in the day.
    "paid_account_payment_reversed": "attention",
    "engine_action_workspace_mismatch": "attention",
    "engine_number_rent_unfunded": "attention",
    # A number moving into a client's workspace that could not be moved after its retries:
    # it still answers where it was, or nobody; one operator task.
    "engine_number_move_failed": "attention",
    # What the voice platform reports about a live call (`call.problem`). One caller heard
    # silence or an apology; a run of them is the healer's to score and page on. A Studio
    # call has no fallback voice, so its failure names our own key as the thing to check.
    "studio_call_voice_failed": "attention",
    "engine_call_voice_failed": "attention",
    "engine_call_model_unanswered": "attention",
    # One of our own keys on the voice platform failed on a call: there is no backup on our
    # own keys, so the remedy is the key or its provider account, and every call on that key
    # fails the same way until it is fixed: a page (D-987).
    "engine_call_own_key_failed": "page",
    # The platform's own status says its records are degraded while calls work: results
    # arrive late and the sweeps catch up. A platform that says calls are down opens the
    # outage incident, which pages through `engine_platform_outage`.
    "engine_platform_status_degraded": "attention",
    # An authenticated in-call action from an address ThinnestAI did not name (D-743): served,
    # because the secret is the credential; an operator confirms the move or rotates.
    "engine_action_source_unexpected": "attention",
    # The healer's number forward (D-743). A refused forward leaves the line on the polite
    # pause, one client and recoverable; a forward left on a restored agent keeps every
    # caller away from it, so it wakes somebody.
    "healer_forward_refused": "attention",
    # A forwarded number that normally brings calls has had none for three days (D-746): one
    # client, and the client is told in the product too. Once per episode.
    "forwarded_line_quiet": "attention",
    # The hourly forwarded-line walk could not check some clients (D-746); it runs again
    # within the hour.
    "forwarded_lines_sweep_incomplete": "attention",
    # The shared trial number's paused line did not take its settings (D-742): callers who
    # ring it back hear the platform's standard sentence; test calls go on.
    "trial_line_agent_not_held": "attention",
    "healer_forward_not_cleared": "page",
    # The same two on Bolna, where the phone company forwards a number on our own account
    # (`engine/carrier_hold.py`). A refusal leaves the agent's own hand-over in place; a number
    # not put back keeps callers from the restored agent, and so does a hold whose record of the
    # number's answering was deleted in the phone company's console.
    "healer_carrier_forward_refused": "attention",
    "healer_carrier_forward_not_restored": "page",
    "carrier_hold_record_lost": "page",
    # A purchase the vendor did not answer clearly. Nothing charged; the client's repeat of the
    # same request finishes it or says it did not happen. A trend, not a page.
    "engine_number_purchase_unconfirmed": "record",
    "engine_call_settled_without_delivery": "attention",
    # D-848. An answered call settled with no transcript after the pipeline's tries: the
    # client sees no conversation for a call that had one.
    "engine_call_answered_without_transcript": "attention",
    # D-931. A call's English never arrived after the language pass's tries. Cosmetic for
    # the client: the lead, outcome and own-language summary stand, and "Try again" works.
    "call_language_pass_exhausted": "attention",
    # D-678 phase 2, call lifecycle. The vendor deleted (or pointed away) a recording we
    # had not copied: unrecoverable against our 90-day floor.
    "recording_source_gone": "page",
    # Every ThinnestAI dial is refused until a human acts: the workspace balance is empty,
    # or the API key is not a full key. Campaigns stall, nobody is rung, nothing is lost.
    "engine_balance_exhausted": "page",
    "engine_key_cannot_place_calls": "page",
    # D-690. A dial refused for our own set-up at the vendor (the agent, its number, the
    # phone provider): every such dial fails until an operator acts, nobody is rung.
    "engine_dial_setup_refused": "page",
    # Our own provider keys run every call on Bolna and on our own loop (D-1097).
    "engine_own_key_failed": "page",
    "carrier_not_configured": "page",
    "carrier_transfer_not_left": "attention",
    "voice_worker_not_configured": "page",
    # D-1121. Production with no engine chosen: every call is refused until one is.
    "engine_not_chosen": "page",
    # D-1098. Asked of the loop itself, before a caller finds out.
    "voice_loop_down": "page",
    "voice_loop_secret_refused": "page",
    "voice_loop_full": "page",
    # D-1097. An agent saved without its backup models still takes calls.
    "engine_backups_refused": "attention",
    # Two changes to one agent at once; the second is refused and its caller tries again.
    "engine_agent_busy": "record",
    # A key that did not reach Bolna's account: calls go on, on an old key or on Bolna's own at
    # its rates, until the old one is revoked.
    "bolna_keys_not_installed": "page",
    "bolna_keys_missing": "attention",
    # The call still ran, on Bolna's account and its bill.
    "engine_own_key_not_used": "attention",
    # Calls still run; with nothing left every one is refused, which pages on its own.
    "bolna_wallet_low": "attention",
    "bolna_call_limit_lower": "attention",
    "bolna_keys_repaired": "attention",
    # No client's call is affected: only what a stranger ringing our test number back hears,
    # or a few minutes of ours paid for while the agent is not removed.
    "bolna_trial_line_failed": "attention",
    # An engine stopped saying which call a tool request is about, so no opt-out and no booking
    # is done on any of its calls.
    "engine_action_call_unnamed": "page",
    # D-690. One calling number used its daily allowance: nothing rang, contacts wait for
    # tomorrow or another number, nothing is lost.
    "engine_number_daily_limit": "attention",
    # D-690, a live agent's call settings at the vendor. Repaired is recovered; drifted is a
    # setting still wrong (a built-in tool that could dial, a hand-over number) until fixed.
    "engine_agent_settings_repaired": "attention",
    "engine_agent_settings_drifted": "page",
    # D-720. A saved setting could not be put on one live agent after its retries; it takes
    # calls on its previous settings until somebody republishes it.
    "live_apply_agent_failed": "attention",
    # An owner's saved line or campaign change was queued while the phone service did not
    # answer, and could not be put live although the service now answers other requests.
    "job_put_live_gave_up": "attention",
    # D-690, per-call cost. A variance is a wrong attested rate on that call's money; a
    # Studio call with no Cartesia cost row understates its cost.
    "engine_call_cost_variance": "page",
    "engine_studio_synthesis_cost_missing": "page",
    # The attested per-minute rate no longer matches what the vendor charges (money is
    # being metered wrong on every call), or the call log matches nothing of ours.
    "engine_charge_mismatch": "page",
    "engine_charge_unmatched": "attention",
    "engine_charge_workspace_unreadable": "attention",
    # D-678 phase 2, in-call actions. Repaired is recovered and bounded; unreachable means a
    # live agent's callers cannot opt out mid-call (the post-call transcript pass still
    # can), which is the compliance tool, so it pages.
    "engine_actions_repaired": "attention",
    # D-688: a live agent's own-voice-key switch did not match its rung and was put back.
    "engine_agent_voice_key_repaired": "attention",
    "engine_actions_unreachable": "page",
    # D-716: a live agent's caller lookup was missing, moved or had no secret we hold, and
    # was put back. Calls in the gap went ahead without the caller's name.
    "engine_caller_lookup_repaired": "attention",
    # D-716: the caller lookup could not be set this time (the vendor showed no secret, or
    # could not sign). Never fails a publish; the drift sweep retries and raises the
    # `engine_caller_lookup_repaired` alarm when it lands.
    "engine_call_start_secret_missing": "record",
    "engine_call_start_signing_unavailable": "record",
    # D-687: a live agent speaks a voice the platform no longer has (a deleted clone), so its
    # callers hear the platform's standard voice. The call works; the voice is wrong.
    "engine_agent_voice_withdrawn": "attention",
    "engine_actions_not_retired": "attention",
    # D-700: a client changed an agent's actions and the vendor was not updated; the in-call
    # door refuses anything not live here, and the drift sweep retries.
    "client_actions_not_synced": "attention",
    # THE BIG RED SWITCH FAMILY, AND ALL OF IT PAGES. Outbound was halted — by an
    # operator, or by a regulator's complaint — and these five each say some version of
    # "dials the vendor already holds may still go out". A halt nobody can prove landed is
    # the one failure in this product that can put calls on the phones of people who asked
    # not to be called, which is a TRAI matter and not an engineering one.
    "dial_recall_unstopped": "page",
    "dial_recall_incomplete": "page",
    "dial_recall_impossible": "page",
    "dial_recall_abandoned": "page",
    "dial_recall_not_queued": "page",
    # The same argument, per number, on the DNC path.
    "dnc_recall_undetermined": "page",
    "dnc_recall_incomplete": "page",
    "dnc_recall_abandoned": "page",
    # No outbound line exists at all: NO campaign on the platform can dial.
    "outbound_pool_empty": "page",
    "dispatch_tick_overrun": "attention",
    "dispatch_tick_overlap": "attention",
    "dispatch_budget_starved": "attention",
    # A tenant whose tick work raised dials nothing until it is fixed: a whole client
    # stopped, which is what `page` is for. The next tick re-raises, so it is one episode.
    "dispatch_tenant_failed": "page",
    # ── Compliance and consent ────────────────────────────────────────────────
    # A campaign generating opt-outs at 10%+ is the shape a TRAI complaint comes from.
    "campaign_complaint_spike": "page",
    # The fast path failed and the POST-CALL pass is the backstop that still runs. A
    # suppression that is late by one pipeline is not a suppression that did not happen.
    "in_call_optout_unattributable": "attention",
    "opt_out_unattributable": "attention",
    # A retention policy that would delete below the regulatory floor. Statutory.
    "retention_below_trai_floor": "page",
    "retention_sweep_truncated": "attention",
    "retention_sweep_incomplete": "attention",
    "copilot_distil_worklist_failed": "attention",
    "weekly_summary_worklist_failed": "attention",
    "weekly_summary_sweep_incomplete": "attention",
    "weekly_summary_unmeterable": "attention",
    "copilot_transcript_sweep_failed": "attention",
    # The assistant's routine tick (D-694). A client's scheduled request did not start.
    "copilot_routines_tick_failed": "attention",
    "copilot_plans_resume_failed": "attention",
    "copilot_routine_fire_failed": "attention",
    # D-937. People are rating one area of Pip's answers down, or its actions are failing.
    # Pip's quality, not an outage: look today, on the scores page.
    "copilot_quality_low": "attention",
    "kb_gloss_worklist_failed": "attention",
    # DPDP §12: the statutory clock has already run out.
    "erasure_requests_overdue": "page",
    "processor_erasure_overdue": "page",
    # The erasure job's own letter to a voice platform (`workers/engine_erasure_requests`): not
    # sent because email is not set up, or sent with an outcome nobody can know. A person sends
    # it by hand; the 30-day overdue page is the backstop.
    "engine_erasure_request_not_sent": "attention",
    "engine_erasure_request_unconfirmed": "attention",
    # D-943. The client's statutory clock, not ours: they answer, we chase.
    "rights_requests_due": "attention",
    "erasure_probe_deadline_exhausted": "attention",
    # The audit chain is the evidence a regulator is shown. A missing link is not
    # re-creatable later.
    "action_audit_unrecorded": "page",
    # D-700: a CRM record or sheet row the caller was told was noted was not written.
    "client_action_not_completed": "attention",
    # An offboarding erasure that reported success and erased nothing.
    "tenant_erasure_mark_failed": "page",
    # ── Leads, notifications, integrations ────────────────────────────────────
    # Nobody can reset a password or accept an invitation — and it is the SAME transport
    # this alert travels on, so a systemic failure here is also the alerting path warning
    # about itself.
    "auth_email_exhausted": "page",
    # The lead is in the CRM and on the client's screen; what failed is one notification.
    # Loud in the console, not in the inbox.
    "hot_lead_notification_exhausted": "attention",
    "hot_lead_no_channel": "attention",
    # Tell my team (D-904): a caller the agent promised a person to, whose team was never
    # told, and a team address that never got its code.
    "team_alert_exhausted": "attention",
    "team_contact_code_exhausted": "attention",
    # Follow-ups (D-940): a run's step failed every retry and the run was ended.
    "follow_up_step_failed": "attention",
    "account_notice_exhausted": "attention",
    "account_notice_no_channel": "attention",
    "account_notice_tenant_missing": "attention",
    "account_notice_unknown_event": "attention",
    "closure_sweep_incomplete": "attention",
    # A background AI sweep crashed on one or more tenants this tick (their work waits).
    "kb_embed_sweep_incomplete": "attention",
    "caller_embed_sweep_incomplete": "attention",
    "copilot_distil_sweep_incomplete": "attention",
    "kb_gloss_sweep_incomplete": "attention",
    "closure_erasure_stuck": "attention",
    "tenant_erasure_redriven": "attention",
    "hot_lead_whatsapp_exhausted": "attention",
    # The once-per-caller "save our number" WhatsApp (D-746) failed every attempt: one caller,
    # one client, never retried.
    "save_number_message_undelivered": "attention",
    # Clients' own WhatsApp through Meta's Embedded Signup (D-784). One client's sending, a
    # template or a number at a time: looked at today, not paged. A stranger's bad signature
    # is noise; a sustained run of them is read on the console like `meta_signature_rejected`.
    "whatsapp_webhook_signature_rejected": "record",
    "whatsapp_template_not_usable": "attention",
    "whatsapp_template_recategorised": "attention",
    "whatsapp_template_quality_low": "attention",
    "whatsapp_account_restricted": "attention",
    "whatsapp_number_quality_dropped": "attention",
    "whatsapp_message_not_delivered": "attention",
    "whatsapp_templates_not_submitted": "attention",
    # A Meta event (template verdict, account or number change) could not be applied after
    # every retry; Meta will not resend it.
    "whatsapp_event_not_applied": "attention",
    # A client's template is still pending at Meta days after submission.
    "whatsapp_templates_stuck_pending": "attention",
    "whatsapp_onboarding_limit_near": "attention",
    "whatsapp_spoken_consent_unconfirmed": "attention",
    # Our queue could not take a verified Meta delivery; Meta redelivers for up to 7 days.
    "whatsapp_hook_deferred": "attention",
    "hot_lead_whatsapp_rejected": "attention",
    "campaign_escalation_exhausted": "attention",
    "campaign_escalation_rejected": "attention",
    "campaign_escalation_unrecordable": "attention",
    "outbound_webhook_exhausted": "attention",
    "delivery_body_not_retained": "attention",
    "meta_page_token_invalid": "attention",
    "meta_leads_retrieval_denied": "attention",
    # Unauthenticated, from anywhere on the internet, with no credential. The class
    # `core/alerting.py`'s docstring already singles out as free to raise.
    "meta_signature_rejected": "record",
    # A lead push (D-942) with the wrong token: usually a client who issued a new address
    # and has not re-pasted it, sometimes a prober. Read on the console, never paged.
    "lead_push_bad_token": "record",
    "meta_batch_over_cap": "attention",
    # ── The reliability path ──────────────────────────────────────────────────
    # arq accepted work for a job name no worker registered AND DROPPED IT. This is deploy
    # skew silently eating side effects.
    "job_function_not_registered": "page",
    # The generic terminal every `Retry` ends at. The jobs whose failure matters have
    # their own code above; mailing the catch-all too would mail each of them twice.
    "job_retries_exhausted": "attention",
    # A job that raised something arq does not retry, without calling `alert()` first
    # (`workers/job_failure`). The job's own work is lost until its next trigger.
    "job_failed_unreported": "attention",
    # Two of the three alarms `core/alerting.py` says this whole path exists for.
    "outbox_dead_letter": "page",
    "outbox_queue_unreachable": "page",
    # Bulk work held because no live bulk worker runs it (L5-01): a document read or a walk
    # a client is waiting on does not start until a person brings the worker back.
    "outbox_bulk_consumer_missing": "page",
    # A published message no run finished (L5-03). It is re-published automatically, and
    # the one that spends its budget pages through `outbox_dead_letter`.
    "outbox_unconsumed": "attention",
    # Migration-queued work waiting for the release that queued it (L5-04): a rollback or
    # a stopped deploy. Safe while it waits; the next forward deploy runs it.
    "outbox_held_for_release": "attention",
    # A knowledge-gap or call-mistake check raised on one call (L5-09): that call's two
    # owner lists are missing; its lead and meter are already written.
    "pipeline_insights_failed": "attention",
    # The unauthenticated edge. Named in `core/alerting.py`'s docstring as fireable "from
    # anywhere on the internet with no credential"; a stranger must not be able to choose
    # when the founder's phone buzzes.
    "webhook_source_rejected": "record",
    "webhook_payload_too_large": "record",
    "webhook_unkeyable": "attention",
    # A non-call engine event (opt-out, erasure, lead, escalation, problem, key change)
    # claimed while arq refused its job: no poller re-reads these, so the event may never
    # be acted on (L5-12). An opt-out among them is hard rule 5.
    "webhook_event_without_job": "page",
    # A SIGNED delivery we could not verify because OUR side failed (the intake key, the
    # secret lookup): every delivery 503s and counts towards the vendor switching the
    # endpoint off (D-678).
    "webhook_intake_unavailable": "page",
    # The engine intake key (D-678) is absent or malformed: no ThinnestAI delivery can be
    # verified and no webhook secret sealed. A credential that is unusable pages.
    "engine_intake_kek_unusable": "page",
    "webhook_body_timeout": "record",
    "webhook_ack_slow": "attention",
    "webhook_claim_timeout": "attention",
    "webhook_payload_mismatch": "attention",
    # ── Money and platform state ──────────────────────────────────────────────
    # THE FOUNDER'S 26-MESSAGE THREAD, and the two rungs above it. D-589 gave FX a
    # three-rung ladder; `fx_source_degraded` says the ladder WORKED (a lower published
    # rung served), and `fx_rate_stale` says every rung is old and costs are converting at
    # the documented fallback. Nothing is broken in either case, no client is billed
    # wrongly, and the condition lasts as long as a vendor's feed is down — which is
    # precisely the shape that must never be an email.
    "fx_source_degraded": "record",
    "fx_rate_stale": "attention",
    "fx_pull_silent": "attention",
    "fx_pull_failed": "attention",
    # The refusal WORKED: an implausible rate was rejected and the previous one still
    # applies. This is the guard reporting a catch, not a loss.
    "fx_rate_implausible": "attention",
    "voice_catalogue_empty": "attention",
    # D-687: the Studio workspace speaks on a voice key that is not our Cartesia one, so its
    # voices are not offered. Nobody's call fails; somebody must fix the key.
    "studio_voice_key_wrong_provider": "attention",
    # D-717: a Studio client workspace was found off our Cartesia key and switched back on
    # by the hourly check. Nothing is broken now; somebody changed it.
    "studio_workspace_repaired": "attention",
    # D-717: a refused Studio switch-on is a refusal to one caller; the hourly check and
    # `studio_workspace_drift` carry the alarm when it persists.
    "studio_account_not_ready": "record",
    "studio_workspace_not_ready": "record",
    # D-727: Studio ready, or the hourly repair, did not read the developer workspace back
    # on; the operator sees the refusal, and the sweep's `studio_developer_drift` carries it.
    "studio_developer_not_ready": "record",
    # D-717: a Studio client workspace is off our key and could not be switched back on, so
    # its Studio calls speak the wrong voice at the wrong price, or none. Pages.
    "studio_workspace_drift": "page",
    # D-727: our developer workspace was found off our key and switched back on, or could
    # not be. Only trial agents speak Studio there, so neither pages.
    "studio_developer_repaired": "attention",
    "studio_developer_drift": "attention",
    # D-688: a rotated Cartesia key did not reach the voice platform. If the old key was
    # revoked, every Studio call stops speaking, with no fallback, so it pages.
    "studio_voice_key_push_failed": "page",
    # D-946: the admin voice comparison's Sarvam key did not reach its workspace. No client
    # hears it, so it does not page.
    "voice_comparison_key_push_failed": "attention",
    # D-764: a rotated Google key did not reach a client workspace on our model. If the old
    # key was revoked, every call there hears an apology instead of an answer: pages.
    "own_model_key_push_failed": "page",
    # D-764: a client workspace was found off our Google key and switched back on. Nothing is
    # broken now; somebody changed it.
    "own_model_workspace_repaired": "attention",
    # D-764: a client workspace is off our Google key and could not be switched back on, so
    # its agents on our model run on another stack at another price. Pages.
    "own_model_workspace_drift": "page",
    # D-834: our developer workspace, where free-trial agents answer on our Google key, was
    # found off it and switched back on, or could not be. Trial agents only: paying clients'
    # own workspaces are unaffected, so attention, like `studio_developer_drift`.
    "own_model_developer_repaired": "attention",
    "own_model_developer_drift": "attention",
    # D-834: Set up developer workspace finished but did not read back ready; the operator
    # read the refusal, and the hourly check carries a persisting state.
    "own_model_developer_not_ready": "record",
    # D-764: a refused switch-on of our Google key is a refusal to one publish; the hourly
    # check and `own_model_workspace_drift` carry it when it persists.
    "own_model_account_not_ready": "record",
    "own_model_workspace_not_ready": "record",
    # D-764: a call on our model with no attested price for the model. The tokens are on the
    # ledger with no cost, never ₹0, and the model should not have been offerable.
    "own_model_tokens_unpriced": "page",
    # D-687, D-688: the voice platform listed voices but none in the band sold as Clear (the
    # setting, or a plan below Pro for the Studio band). Not paged: the account answered,
    # nothing a live call speaks broke this hour, and the fix is an operator's daylight act.
    "voice_catalogue_no_studio_band": "attention",
    # The voice platform said its own-key voice list may be short; it was applied without
    # withdrawing anything, so no client loses a voice. Asked again next hour.
    "voice_catalogue_partial": "attention",
    # A client's calls-at-once cap did not read back as set on the voice platform. Nobody's
    # call fails; the client may hold more or fewer lines than chosen until it is saved again.
    "engine_call_lines_not_saved": "attention",
    # A stored or vendor-returned id would have turned one vendor route into another; the
    # request was never sent. Not paged: nothing was changed on the platform.
    "engine_path_refused": "attention",
    "voice_catalogue_sync_failed": "attention",
    # Payments cannot be verified at all, so money is arriving and nothing is crediting it.
    "razorpay_webhook_unconfigured": "page",
    # Unauthenticated internet noise, same class as `webhook_source_rejected` — and the
    # one `core/alerting.py` names by hand.
    "razorpay_webhook_bad_signature": "record",
    "razorpay_unknown_tenant": "page",
    # THE ONE THE BRIEF SINGLES OUT: a client was debited and their wallet did not move.
    "razorpay_money_unapplied": "page",
    # The order exists at the provider and not here: the client can pay into a void.
    "topup_attempt_not_recorded": "page",
    "topup_settlement_silent": "page",
    "topup_settlement_scan_incomplete": "attention",
    # The backstop that would otherwise FIND `topup_settlement_silent` is itself down, so
    # a client's money can now go missing unobserved.
    "topup_settlement_sweep_abandoned": "page",
    # D-699. Captured on an international card although the account should refuse them:
    # credited, and the dashboard setting needs checking in daylight.
    "razorpay_international_payment": "attention",
    # A refund we promised a client did not reach them.
    "razorpay_refund_failed": "page",
    # A client's bank disputed a payment: outbound is paused and a response is due by a date.
    "payment_dispute_opened": "page",
    "platform_fee_payment_disputed": "page",
    "payment_dispute_action_required": "page",
    # The webhook leg lost a delivery and reconciliation recorded it: the money is right,
    # the webhook set-up needs a look.
    "razorpay_reconciliation_credited": "attention",
    # Money at Razorpay the ledger cannot explain.
    "razorpay_reconciliation_unexplained": "page",
    "razorpay_reconciliation_failed": "attention",
    # One client's auto-recharge switched itself off after repeated failures; they are told.
    "auto_recharge_disabled": "attention",
    # Our code raised for some wallets in a sweep tick; it runs again in five minutes.
    "auto_recharge_sweep_crashed": "attention",
    # A captured recharge we could not credit: the client paid and the wallet does not show it.
    "auto_recharge_capture_unplaced": "page",
    "payment_notice_no_billing_email": "attention",
    "rate_card_notice_fanout_budget_reached": "attention",
    "rate_card_notice_no_billing_email": "attention",
    # D-890: a grant or a conversion that could not be told to everyone it should reach.
    "comp_notice_no_billing_email": "attention",
    "comp_notice_no_superadmin_email": "attention",
    "comp_notice_undelivered": "attention",
    # A partner is owed a referral reward and nothing is credited until someone acts (D-1055).
    "partner_reward_unpriced": "attention",
    "partner_reward_partner_gone": "attention",
    # A client asked for more calls at once and no operator has an email address.
    "call_lines_request_no_operator_email": "attention",
    # D-889: lead-detail suggestions and the rebuild of what an agent asks.
    "lead_suggestions_unavailable": "attention",
    "collect_rebuild_not_delivered": "attention",
    # Pip's repair of an existing script's faulted lines crashed (`workers/script_heal`).
    "script_heal_crashed": "attention",
    "wallet_alert_no_billing_email": "attention",
    # D-707 monthly platform fee. Money not raised or not placed; each re-runs next hour or
    # is reconciled by hand. A paid fee we cannot match is real money, so it pages.
    "platform_fees_unissued": "attention",
    "platform_fee_unpriced": "attention",
    "platform_fee_sweep_truncated": "attention",
    "platform_fee_notice_no_billing_email": "attention",
    "platform_fee_payment_unmatched": "page",
    # A second payment for a fee already settled: money received that nothing records.
    "platform_fee_paid_twice": "page",
    # The cap doing exactly its job. One client's outbound stopped, by their own configured
    # ceiling — a thing to see on a screen, not to be woken for.
    "tenant_spend_capped": "attention",
    # The 80% heads-up. It will fire for every healthy growing account, by design.
    "tenant_spend_cap_approaching": "record",
    # Dashboard AI is now off for EVERY tenant.
    "ai_platform_brake_tripped": "page",
    "ai_platform_brake_near": "attention",
    # Money leaking a fraction of a rupee at a time, per assist. Real, and not a 3am
    # problem: `usage_events` keeps the evidence and the price can be back-applied.
    "ai_assist_unmeterable": "attention",
    "ai_usage_incomplete": "attention",
    # D-827. One client's AI-written examples not refreshed: the copy in use stays, so the
    # client loses nothing today; an operator looks at the model's health.
    "business_copy_unavailable": "attention",
    "business_copy_sweep_truncated": "attention",
    # An account reached the in-app assistant's daily fair-use cap (D-694). Bounded, one
    # account, and the client has already been told; an operator decides whether to raise it.
    "copilot_fair_use_reached": "attention",
    "ai_assist_unknown_provider": "attention",
    "kb_gloss_unmeterable": "attention",
    "kb_ocr_unmeterable": "attention",
    "admin_ai_assist_unmeterable": "attention",
    "admin_ai_assist_unknown_provider": "attention",
    # A platform AI provider's main leg is failing (`core/provider_health.py`): the copilot is
    # answering on the standby, or extraction and embeddings are not landing at all. It
    # pages because the founder asked to be told, and REPEATS hourly while open
    # (`REPEAT_WHILE_OPEN_S`) because one provider outage is otherwise one email at 4am and
    # silence for the rest of the day.
    "ai_provider_degraded": "page",
    # The platform's Gemini assistant leg cannot serve (attestation, price or key missing),
    # so Pip and the dashboard assists answer on a backup until an operator records it.
    "assistant_gemini_unavailable": "attention",
    # One Pip Gemini model is unpriced and another answers in its place: Pip is working.
    "assistant_gemini_model_substituted": "record",
    # The KEK cannot decrypt this deployment's credentials: no vendor call can be made.
    "platform_secret_unreadable": "page",
    # "Informational, and deliberately loud" — and the loud half stays, one rung down. It
    # fires on a rare deliberate act that is already in `audit_log`, and its real value is
    # as a tripwire somebody reads, which a console row serves.
    "platform_secret_set": "attention",
    # Same tripwire as an install, for the opposite act: a removal stops a vendor leg.
    "platform_secret_removed": "attention",
    "platform_config_never_loaded": "attention",
    "platform_config_stale": "attention",
    # A stored console value no longer validates and the code default runs instead.
    "platform_config_row_invalid": "attention",
    # An operator is standing at the console doing this on purpose.
    "maintenance_drain_forced": "attention",
    "maintenance_voice_unsupported": "record",
    "maintenance_voice_incomplete": "attention",
    "maintenance_notice_exhausted": "attention",
    "maintenance_notice_no_channel": "attention",
    "maintenance_notice_unknown_kind": "attention",
    # ── Identity, auth and the request edge ───────────────────────────────────
    # One 500. The family is broad (one fingerprint per exception class), and a real
    # outage reads as a WALL of these on `/admin/ops/alerts` — which is legible — rather
    # than as a bucket-emptying storm in an inbox, which is not.
    "unhandled_exception": "attention",
    # A cancelled statement answered 503 "try again": the same family as a 500, recoverable.
    "database_busy": "attention",
    "client_ip_unresolved": "attention",
    # THE FOUR DEPLOYS. See `docs/ROADMAP.md` D-591 and the note in `core/bootstrap.py`:
    # a handler only ever runs on SIGTERM/SIGINT, and both are an orchestrator or a person
    # asking this process to stop. The restarts that are NOT ordinary — OOM, a hard crash,
    # SIGKILL — never reach this handler at all, so nothing here can distinguish a deploy
    # from an incident because every signal that reaches it IS an orderly stop.
    "signal_received": "record",
    # It happened in a VISITOR'S browser. Extension-scheme reports are already dropped
    # before this fires (`security/routes.py`), and what survives is a CDN, a proxy or our
    # own policy being narrow — a console-screen problem, found by reading a page.
    "csp_violation": "record",
    # ── Quality ───────────────────────────────────────────────────────────────
    "qa_sample_draw_failed": "attention",
    "qa_sample_draw_truncated": "attention",
    "trial_erasure_blocked": "attention",
    "trial_sweep_truncated": "attention",
    "trial_sweep_failed": "attention",
    "campaign_engine_agent_sweep_failed": "attention",
    "trial_notice_no_billing_email": "attention",
    "trial_ending_sweep_truncated": "attention",
    "trial_ending_notice_failed": "attention",
    "qa_sample_draw_abandoned": "attention",
    "kb_digest_content_refused": "attention",
    "kb_digest_undelivered": "attention",
    "kb_digest_sweep_abandoned": "attention",
    # ── The host backup chain ─────────────────────────────────────────────────
    # THE RULE FOR THIS WHOLE SECTION: `page` when the answer to "can we restore this
    # database tonight" is NO or UNKNOWN, `attention` when the answer is still yes and
    # something around it is degraded. An unknown is not softer than a no — the night you
    # need the backup is not the night to find out.
    "basebackup_failed": "page",
    # Storage grows; the index row says recoverability is unaffected.
    "basebackup_prune_failed": "attention",
    "base_backup_stale": "page",
    "no_base_backup": "page",
    "backup_list_failed": "page",
    "backup_list_unparseable": "page",
    "archiver_failing": "page",
    "archiver_never_succeeded": "page",
    "archive_stale": "page",
    # Keeps growing and the cluster stops accepting writes.
    "pg_wal_backlog": "page",
    "pg_wal_oversize": "page",
    # Tonight's backup exists; old dumps simply linger a day longer.
    "predeploy_dump_prune_failed": "attention",
    "wal_chain_broken": "page",
    # Segments not yet uploaded (none lost) right after a WAL switch, or an undetermined
    # timeline: normal for one run, a problem only if it persists.
    "wal_chain_warning": "attention",
    # UNVERIFIED, not broken: the base backups exist and restore to their own timestamps.
    # What is unproven is point-in-time recovery across the archive.
    "wal_verify_failed": "attention",
    "wal_verify_unparseable": "attention",
    # Nothing on this host can back anything up, and nothing here can check.
    "walg_unavailable": "page",
    "health_db_unreachable": "attention",
    "health_pg_wal_unreadable": "attention",
    "backup_health_gap": "attention",
    # Not scheduled, not armed, not firing: three spellings of "that backup will not run".
    "backup_timer_missing": "page",
    "backup_timer_inactive": "page",
    "backup_timer_not_firing": "page",
    # The index row opens "Backups are healthy". What failed is the dead man's telemetry.
    "backup_heartbeat_undelivered": "attention",
    "offsite_pgdump_failed": "page",
    # A dump far smaller than last night's is the shape an RLS-FILTERED dump takes — an
    # offsite copy that exists, restores, and is missing most of the fleet's data.
    "offsite_dump_shrank": "page",
    "offsite_encrypt_failed": "page",
    "offsite_upload_failed": "page",
    "offsite_readback_failed": "page",
    "offsite_digest_mismatch": "page",
    # Redis holds in-flight jobs, not the record of anything. Losing tonight's copy loses
    # a queue, not a customer.
    "offsite_redis_missing": "attention",
    # THE META-ALARMS, and they page for the reason nothing else in this file does: they
    # say THE ALERTING PATH ITSELF IS BROKEN. Mailing them may well fail too — the host
    # relay and the Python transport are different legs, so it may well not — and the cost
    # of trying is one message against the cost of a silent pager.
    "alert_delivery_failed": "page",
    "alert_delivery_unconfigured": "page",
    # ── Schedules and certificates ────────────────────────────────────────────
    # Expiry takes down every hostname this product is served from, for every client, at
    # once. It fires daily for up to 21 days, which used to make it noise; the onset/clear
    # transition in `core/alerting.py` now mails it once per episode.
    "tls_certificate_expiring": "page",
    # We cannot read our own certificate: either nginx is down or we are blind to the row
    # above until the day it stops working.
    "tls_certificate_unreadable": "page",
    "campaign_schedule_expired": "attention",
    "campaign_schedule_unparseable": "attention",
    "campaign_schedule_kind_unknown": "attention",
    "campaign_recurrence_unreadable": "attention",
    "campaign_recurrence_skipped": "attention",
    # Our margin, not a client's wallet: the engine is charging for synthesis we already
    # pay Cartesia for. Per call, re-derivable from `usage_events`, and correctable.
    "engine_billed_byok_tts": "attention",
    "engine_kb_account_listing_incomplete": "attention",
    "engine_kb_orphans_detected": "attention",
    "kb_orphan_sweep_abandoned": "attention",
    # An owner's ID image held past its 30-day hold (D-692). Attention, not a page: the
    # next nightly tick retries, but a person's ID kept past its stated life is a broken
    # promise an operator should see the same day.
    "kyc_owner_id_purge_abandoned": "attention",
    "kyc_purge_stuck": "attention",
    # A client has waited a day for a KYC decision only we can make, and cannot dial out
    # until we do. A page mails once per episode; the 30-minute check keeps it open.
    "kyc_review_overdue": "page",
    "kyc_decision_notice_no_address": "attention",
    # D-1117: a client's way to its new number.
    "new_number_notice_no_address": "attention",
    "number_application_turned_down": "attention",
    # The DigiLocker provider refused or did not answer a client's start or return (D-692).
    # The client sees the refusal and can retry or upload documents instead; nothing is
    # lost, so attention rather than a page.
    "verification_provider_refused": "attention",
    "verification_provider_unreachable": "attention",
    # Our server's IPv4 is not on the provider's allow-list: every DigiLocker run fails
    # until an operator adds it, so attention the same day rather than a page.
    "verification_provider_ip_not_whitelisted": "attention",
    # THE EXTERNAL SEARCH INDEX DISAGREES WITH THE PUBLISHED CORPUS: a publish or a
    # withdrawal committed and box 3 would not take the change. `attention` for the pack
    # alarm's reason exactly — bounded to one source, invisible to the client's agent (the
    # pack answers the phone) and self-healing, because the sync is difference-driven and
    # the sweep selects the same documents until it succeeds. It is not `record`, because a
    # WITHDRAWAL that failed leaves content the client has retracted still searchable.
    "supermemory_index_sync_failed": "attention",
    "kb_index_sync_truncated": "attention",
    # AN ERASURE CANNOT REACH A COPY. Rows say this account's knowledge was written into
    # box 3 and this deployment holds no credential for it, so nothing can address the
    # documents. A page rather than `attention`: the erasure is blocked (deliberately — no
    # certificate is issued over content we cannot remove) and only an operator restoring
    # the credential can unblock it.
    "supermemory_index_purge_failed": "page",
    "kb_embed_unmeterable": "attention",
    "kb_embed_unusable_response": "attention",
    # THE SCHEMA CONTRADICTS THE DEPLOYMENT: the column is not as wide as the vectors this
    # deployment buys, so NO knowledge can be embedded for anybody until a migration runs.
    # Its twin ends the whole caller sweep.
    "kb_embed_width_mismatch": "page",
    "caller_embed_width_mismatch": "page",
    "kb_embed_worklist_failed": "attention",
    # The gloss was bought and stored and the SPARSE KEY built from it was not rebuilt, so
    # cross-script questions keep missing those chunks. Degraded retrieval on one arm, and
    # the next tick re-selects the same rows by difference — attention, never a page.
    "kb_gloss_rekey_failed": "attention",
    # A publish reached some of a client's agents and others kept the previous version
    # (D-689). The catch-up converges it without anyone acting; attention, never a page.
    "kb_fan_out_incomplete": "attention",
    "pinned_facts_not_delivered": "attention",
    # An agent keeps its previous facts known by heart (D-896); calls are answered, at most
    # a lookup slower. The nightly sweep or the next knowledge change tries again.
    "hot_facts_not_delivered": "attention",
    "hot_facts_sweep_truncated": "attention",
    # Pip's hourly notes pass (D-936) did not reach every account; the rest are next hour.
    "pip_notes_sweep_truncated": "attention",
    # An archived agent's vendor copy of the client's knowledge would not come down. It
    # stays claimed and the agent answers no calls, so it is billing and tidiness only.
    "kb_retired_agent_copy_left": "attention",
    "caller_embed_unusable_response": "attention",
    "caller_embed_unmeterable": "attention",
    "caller_embed_worklist_failed": "attention",
    # Rows of caller data that a DPDP erasure structurally CANNOT reach. An erasure that
    # reports success and leaves personal data behind is the worst shape a §12 failure has.
    "caller_subject_key_unreachable": "page",
    # Both refuse a dial before it leaves, so nothing is lost and the contact keeps its
    # place; sustained `carrier_lines_busy` means the account's line count is too small.
    "carrier_dial_precondition_failed": "attention",
    "carrier_lines_busy": "attention",
    # The auto-healer (D-701). A sustained dip is already being repaired and the client
    # told, so it is read on the board; a broken line, a platform outage, a relapse, a hold
    # the platform refused and an incident that needs a person are each callers going
    # unanswered or a repair that has run out, and wake somebody.
    "agent_health_degraded": "attention",
    "agent_health_truncated": "attention",
    # An operator's own status post: the incident is the record, nobody needs waking.
    "status_post": "record",
    "agent_line_broken": "page",
    "engine_platform_outage": "page",
    "healer_needs_person": "page",
    # The healer is what turns other alarms into incidents, client notices and pages; a
    # step of it not running is every one of those silently not happening.
    "healer_step_failing": "page",
    "healer_line_relapsed": "page",
    "healer_line_hold_failed": "page",
    # D-987, failures callers hear. The healer moving an agent to a backup voice (and back)
    # is handled and the owner told: work and a record. A probe that fails, a second failure
    # on one agent, failures spread over agents or one voice, a switch that cannot be made
    # or has nothing to move to, the switch breaker, a relapse and a fast burn of the call
    # objective are callers not being heard right now, and wake somebody.
    "agent_voice_failed": "record",
    "agent_silent_call": "record",
    "voice_switched": "attention",
    "voice_restored": "record",
    "voice_probe_failed": "page",
    "caller_heard_failure_repeat": "page",
    "voice_domain_failing": "page",
    "voice_switch_failed": "page",
    "voice_switch_no_fallback": "page",
    "voice_switch_breaker": "page",
    "voice_switch_relapsed": "page",
    "call_objective_fast_burn": "page",
    "call_objective_slow_burn": "attention",
    # Callers ringing straight back after short or silent calls: the line check runs and the
    # agent's calls are read; one agent, so work.
    "agent_repeat_hangups": "attention",
    # A script change followed by worse calls: a rollback proposal waits for the owner.
    "publish_watch_drop": "attention",
    # Every automatic action stopped because too many ran at once: nothing repairs itself
    # until a person looks.
    "healer_action_breaker": "page",
}


#: CODE FAMILIES — a severity for a code built at runtime rather than typed.
#:
#: Two `ProblemError` sites compose their code from a value they do not know until they
#: fail: `core/errors.py` relays an unhandled `HTTPException` as `http_{status_code}`, and
#: `workers/extraction.py` names an assist refusal `assist_{reason}`. Neither can be
#: enumerated — `http_` alone spans every 5xx a dependency can return — so an exact-match
#: registry could never cover them, and they sat in `DEFAULT_SEVERITY`'s fail-loud arm.
#:
#: A PREFIX TABLE RATHER THAN A PATTERN LANGUAGE. Matching is longest-prefix and nothing
#: else: no globs, no regexes, no ordering subtleties to reason about at 3am. The exact
#: table always wins, so a single member of a family can still be lifted or lowered on its
#: own merits without touching this.
ALARM_SEVERITY_FAMILIES: dict[str, Severity] = {
    # The generic HTTP relay. `internal_error`'s argument, one layer out: a real outage is
    # a WALL of these, which is legible on a board and illegible in an inbox.
    "http_": "attention",
    # The dashboard-AI capability ladder refusing — no credential, no attested price, the
    # disclosed fallback declined. The client was told honestly and an operator installs a
    # key when they next look; nobody is woken to paste one.
    "assist_": "attention",
}


#: REPEAT WHILE OPEN — seconds between reminder emails for a `page` whose episode is still
#: open. Everything not named here mails on onset only (D-591), which is right for a
#: condition somebody fixes once; it is wrong for one that can stay broken for hours while
#: the product quietly degrades, where a single 4am email is easy to sleep through. A
#: reminder is still bounded by the onset machinery: it goes out only from a notice that
#: reaches the delivery thread, so a condition that stops firing stops reminding.
#: `scripts/check_alarm_wiring.py` refuses an entry whose code is not a raised `page`.
REPEAT_WHILE_OPEN_S: dict[str, float] = {
    "ai_provider_degraded": 3600.0,
}


def repeat_while_open(code: str) -> float | None:
    """This code's reminder interval while its episode stays open, or None (onset only)."""
    return REPEAT_WHILE_OPEN_S.get(code)


def severity_of(code: str) -> Severity:
    """This code's severity — exact entry first, then its FAMILY, then the default.

    The family arm exists for codes composed at runtime (`http_502`, `assist_no_credential`)
    which an exact table cannot enumerate; see `ALARM_SEVERITY_FAMILIES`. Longest prefix
    wins so a narrower family can be carved out of a wider one later without re-ordering
    anything, and the exact table always beats both — lifting one member of a family on its
    own merits stays a one-line change.

    A code with a `:` suffix (`unhandled_exception:IntegrityError`, whose class rides in
    the code so two crash classes do not share one suppression slot) is classified by its
    base code, the way `alarm_guide.base_code` finds its summary and index row.
    """
    exact = ALARM_SEVERITY.get(code)
    if exact is None:
        exact = ALARM_SEVERITY.get(code.split(":", 1)[0])
    if exact is not None:
        return exact
    best: tuple[int, Severity] | None = None
    for prefix, severity in ALARM_SEVERITY_FAMILIES.items():
        if code.startswith(prefix) and (best is None or len(prefix) > best[0]):
            best = (len(prefix), severity)
    return best[1] if best is not None else DEFAULT_SEVERITY


def is_emailed(severity: Severity) -> bool:
    """Does this rung leave the building?"""
    return severity in EMAILED_SEVERITIES


__all__ = [
    "ALARM_SEVERITY",
    "ALARM_SEVERITY_FAMILIES",
    "DEFAULT_SEVERITY",
    "EMAILED_SEVERITIES",
    "REPEAT_WHILE_OPEN_S",
    "SEVERITIES",
    "Severity",
    "is_emailed",
    "repeat_while_open",
    "severity_of",
]
