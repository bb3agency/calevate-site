"""WHYB Voice API — FastAPI modular monolith.

Run: uv run uvicorn apps.api.main:app --reload --port 8000

Module boundaries (TRD §1): tenancy, agents, engine, campaigns, ingest, postcall,
crm, analytics, billing, kb, integrations, compliance, audit. Each module owns its
tables; no cross-module SQL; they talk through service interfaces.

The bootstrap order is locked in `core/bootstrap.py` (BACKEND-PATTERNS §2) — this
file only declares WHICH routers the monolith mounts.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import suppress
from typing import Final

from fastapi import FastAPI

from apps.api.core.bootstrap import create_app, on_exit_signal
from apps.api.core.errors import install_error_handlers
from apps.api.core.platform_config import refresh as refresh_platform_config
from apps.api.core.platform_config import start_config_refresher, stop_config_refresher
from apps.api.core.rbac import assert_policy_registry_complete
from apps.api.db.session import get_engine
from apps.api.flags.registry import assert_flag_registry_wellformed
from apps.api.live.capture import LIVE_DRAIN_S, drain_in_flight, install_change_capture
from apps.api.live.hub import end_live_streams, stop_hub
from apps.api.ops.fx_rates import start_fx_refresher, stop_fx_refresher
from apps.api.ops.pricing_snapshot import start_pricing_refresher, stop_pricing_refresher
from apps.api.public_api.middleware import PublicApiMiddleware

#: The most a starting process waits for the console's settings.
FIRST_CONFIG_READ_S: Final = 5.0


async def _startup() -> AsyncIterator[None]:
    """Begin polling `platform_config_version` (PLATFORM-CONFIG §6).

    ONE LINE, and it is the whole adoption surface: from here on, a value changed in the
    ops console — or in psql at 3am — reaches this process within a few seconds with no
    restart, through the `get_settings()` every handler already calls. A deployable that
    does NOT call this runs on `os.environ` plus code defaults, exactly as it did before
    this feature existed, which is what makes the adoption per-service and reversible.

    It is started here rather than inside `create_app` deliberately. `create_app` is
    shared with voice-runtime, and putting a background poll into every service by
    default would decide hard rule 3's question — what may run beside the webhook path —
    on that service's behalf, in a file its owner does not read. `start_config_refresher`
    is idempotent, so adopting it there later is the same single line.

    `start_pricing_refresher` is the same adoption for the attested-price seam: it installs
    the two sync readers billing/ and the picker consume (`ops/pricing_snapshot.py`) and
    begins polling `platform_model_prices`. Started HERE and not in `create_app` for the
    identical reason — it is a background poll, and voice-runtime must not inherit one. The
    WORKER PROCESS CALLS IT TOO (`apps/workers/settings.py::startup`), and this paragraph
    used to say it only "should ... once an OpenAI/Google model is selectable, until then
    only Azure is offerable". Both halves are dead: all three provider legs are on offer
    (`agents/llm_models.offerable_models`), and the worker is where the dashboard assist is
    actually billed — running it with no reader installed priced every non-Azure assist off
    a catalogue figure that hard rule 7 forbids reaching `unit_cost_paid`.

    `start_fx_refresher` is the third, and it puts the PUBLISHED USD→INR rate into this
    process's memory so a vendor's dollars convert at it without a database round trip. The
    worker calls it too — that is where recurring charges are metered — and the API converts
    on every number-rental quote and cost preview it serves, and a process reading a
    different rate from its neighbour is exactly the disagreement this seam exists to
    prevent. voice-runtime deliberately does NOT: it parses a webhook into a `CallEvent` and
    never meters, so it would inherit a background poll for a number it does not use (hard
    rule 3), and its parse falls back to the configured rate as it always has.
    """
    start_config_refresher()
    # Read once before the first request, so a save in the first seconds cannot publish an agent
    # with the server's own settings in place of the console's. With the store down this process
    # still starts, on those.
    with suppress(TimeoutError):
        await asyncio.wait_for(refresh_platform_config(), timeout=FIRST_CONFIG_READ_S)
    start_pricing_refresher()
    start_fx_refresher()
    install_change_capture(get_engine())
    # Open live streams end the moment SIGTERM arrives, so they do not hold uvicorn's drain
    # (and the deploy) for `--timeout-graceful-shutdown`.
    loop = asyncio.get_running_loop()

    def _end_live_streams() -> None:
        loop.call_soon_threadsafe(end_live_streams)

    forget_exit = on_exit_signal(_end_live_streams)
    try:
        yield
    finally:
        forget_exit()
        # AND THEY ARE STOPPED, WHICH THEY WERE NOT: this hook ended at the bare `yield`
        # above and `create_app` consumed it to that point and abandoned it, so every one
        # of these polls outlived the drain that was meant to end it. What an operator saw
        # on an ORDINARY deploy was a burst of database and Redis failures from tasks
        # reading through pools being closed under them — errors indistinguishable from a
        # real outage — and under `--reload` and in tests each restart left another poller
        # running against the same stores. The same leak `core/bootstrap` records as
        # already fixed for the Redis client and the ARQ pool.
        #
        # The order and the shape are `apps/workers/settings.shutdown`'s, deliberately, so
        # the fleet has one answer: the two polls that hold a DATABASE SESSION go first
        # (FX and pricing both read through the session pool `_shutdown` is about to tear
        # down), config last, and each independently — a stop that raises must not keep
        # the next task alive.
        # The live-stream subscription first: it holds a Redis connection of its own and
        # nothing else depends on it.
        with suppress(Exception):
            await stop_hub()
        with suppress(Exception):
            await asyncio.wait_for(drain_in_flight(), timeout=LIVE_DRAIN_S)
        with suppress(Exception):
            await stop_fx_refresher()
        with suppress(Exception):
            await stop_pricing_refresher()
        with suppress(Exception):
            await stop_config_refresher()


app: FastAPI = create_app(
    service="api", title="WHYB Voice API", version="0.1.0", on_startup=_startup
)
install_error_handlers(app)
# Outermost, so every `/api/v1/` answer leaves with its version, limits and activity
# entry, the problem documents the inner layers write included (`public_api/middleware.py`).
app.add_middleware(PublicApiMiddleware)


def _mount_routers(application: FastAPI) -> None:
    """Imports are local so a router import error names the module that broke."""
    from apps.api.actions.routes import router as actions_router
    from apps.api.admin.account_routes import router as tenant_account_router
    from apps.api.admin.business_copy_routes import router as business_copy_admin_router
    from apps.api.admin.business_type_routes import router as business_type_router
    from apps.api.admin.closure_routes import router as tenant_closure_router
    from apps.api.admin.engine_retirement_routes import router as engine_retirement_router
    from apps.api.admin.health_routes import router as client_health_router
    from apps.api.admin.holds_routes import router as hold_queue_router
    from apps.api.admin.members_routes import router as tenant_members_router
    from apps.api.admin.number_routes import router as number_supply_router
    from apps.api.admin.operator_routes import router as operator_router
    from apps.api.admin.routes import router as admin_router
    from apps.api.agents.call_handling_routes import admin_router as call_handling_admin_router
    from apps.api.agents.call_handling_routes import router as call_handling_router
    from apps.api.agents.call_mistake_routes import ops_router as ops_call_mistakes_router
    from apps.api.agents.call_mistake_routes import router as agent_call_mistakes_router
    from apps.api.agents.call_outcomes_routes import agent_router as call_outcomes_agent_router
    from apps.api.agents.call_outcomes_routes import router as call_outcomes_router
    from apps.api.agents.company_training_routes import router as company_training_router
    from apps.api.agents.engine_catalogue_routes import router as engine_catalogue_router
    from apps.api.agents.experiment_routes import router as experiment_router
    from apps.api.agents.field_suggestion_routes import admin_router as lead_suggestions_admin
    from apps.api.agents.field_suggestion_routes import router as lead_suggestions_router
    from apps.api.agents.first_words_audio import router as first_words_router
    from apps.api.agents.handoff_routes import router as handoff_router
    from apps.api.agents.lead_fields_routes import admin_notes_router as job_notes_admin_router
    from apps.api.agents.lead_fields_routes import admin_router as lead_fields_admin_router
    from apps.api.agents.lead_fields_routes import router as lead_fields_router
    from apps.api.agents.llm_routes import admin_router as llm_defaults_admin_router
    from apps.api.agents.llm_routes import router as llm_defaults_router
    from apps.api.agents.prompt_routes import router as prompt_admin_router
    from apps.api.agents.publishing_routes import router as publishing_router
    from apps.api.agents.readiness_routes import router as readiness_router
    from apps.api.agents.reply_length_routes import admin_router as reply_length_admin_router
    from apps.api.agents.routes import router as agents_router
    from apps.api.agents.script_routes import router as script_router
    from apps.api.agents.trial_call_routes import router as trial_calls_router
    from apps.api.agents.voice_notes_routes import router as voice_notes_router
    from apps.api.agents.voice_tuning_routes import admin_router as voice_tuning_admin_router
    from apps.api.agents.voice_tuning_routes import router as voice_tuning_router
    from apps.api.analytics.routes import router as analytics_router
    from apps.api.announcements.routes import admin_router as announcements_admin_router
    from apps.api.announcements.routes import router as announcements_router
    from apps.api.api_keys.routes import router as api_keys_router
    from apps.api.authn.client_accounts_routes import router as client_accounts_router
    from apps.api.authn.mobile_number_routes import router as mobile_number_router
    from apps.api.authn.routes import (
        admin_auth_router,
        client_auth_router,
        invite_router,
    )
    from apps.api.authn.self_serve_routes import router as self_serve_auth_router
    from apps.api.authn.stay_signed_in_routes import router as stay_signed_in_router
    from apps.api.billing.ai_quota_routes import router as ai_quota_router
    from apps.api.billing.auto_recharge_routes import router as auto_recharge_router
    from apps.api.billing.cap_routes import router as caps_router
    from apps.api.billing.comp_routes import router as comp_admin_router
    from apps.api.billing.credit_routes import lots_router as credit_lots_admin_router
    from apps.api.billing.credit_routes import router as credits_admin_router
    from apps.api.billing.history_routes import router as billing_history_router
    from apps.api.billing.payment_admin_routes import router as payments_admin_router
    from apps.api.billing.payment_routes import public_router as public_rate_card_router
    from apps.api.billing.payment_routes import refund_router
    from apps.api.billing.payment_routes import router as topups_router
    from apps.api.billing.payment_routes import webhook_router as razorpay_router
    from apps.api.billing.platform_fee_routes import admin_router as platform_fee_admin_router
    from apps.api.billing.platform_fee_routes import router as platform_fee_router
    from apps.api.billing.referral_routes import public_router as public_partner_terms_router
    from apps.api.billing.referral_routes import router as partner_link_router
    from apps.api.billing.routes import client_router as billing_invoice_router
    from apps.api.billing.routes import router as billing_admin_router
    from apps.api.billing.spend_routes import client_router as billing_spend_router
    from apps.api.billing.spend_routes import router as spend_admin_router
    from apps.api.billing.tier_routes import router as billing_tiers_router
    from apps.api.billing.trial_routes import router as trials_admin_router
    from apps.api.billing.wallet_routes import router as wallet_router
    from apps.api.callbacks.routes import router as callbacks_router
    from apps.api.campaigns.account_improve_routes import router as account_improve_router
    from apps.api.campaigns.archive_admin_routes import router as campaign_archive_admin_router
    from apps.api.campaigns.engine_number_routes import router as own_numbers_router
    from apps.api.campaigns.improve_routes import router as campaign_improve_router
    from apps.api.campaigns.new_number_routes import admin_router as new_numbers_admin_router
    from apps.api.campaigns.new_number_routes import router as new_number_router
    from apps.api.campaigns.number_pricing_routes import (
        router as number_pricing_router,
    )
    from apps.api.campaigns.provisioning_routes import router as numbers_router
    from apps.api.campaigns.routes import router as campaigns_router
    from apps.api.campaigns.workspace_routes import router as campaign_workspace_router
    from apps.api.compliance.a2p_filing_routes import board_router as a2p_filing_board_router
    from apps.api.compliance.a2p_filing_routes import tenant_router as a2p_filing_router
    from apps.api.compliance.autodialer_routes import router as autodialer_notice_router
    from apps.api.compliance.call_purpose_routes import router as call_purpose_router
    from apps.api.compliance.caller_memory_routes import router as caller_memory_router
    from apps.api.compliance.caller_notice_routes import router as caller_notice_router
    from apps.api.compliance.carrier_complaint_routes import (
        admin_router as call_complaints_admin_router,
    )
    from apps.api.compliance.carrier_complaint_routes import router as call_complaints_router
    from apps.api.compliance.consent_routes import call_router as call_consent_router
    from apps.api.compliance.consent_routes import router as messaging_consent_router
    from apps.api.compliance.deletion_routes import router as deletion_router
    from apps.api.compliance.dnc_routes import router as dnc_router
    from apps.api.compliance.export_routes import router as subject_export_router
    from apps.api.compliance.kyc_admin_routes import router as kyc_admin_router
    from apps.api.compliance.kyc_routes import router as kyc_router
    from apps.api.compliance.kyc_routes import webhook_router as kyc_webhook_router
    from apps.api.compliance.national_dnd_routes import (
        campaign_router as preference_scrub_router,
    )
    from apps.api.compliance.national_dnd_routes import (
        global_router as global_dnc_router,
    )
    from apps.api.compliance.outbound_pledge_routes import router as outbound_pledge_router
    from apps.api.compliance.processor_erasure_routes import router as vendor_deletions_router
    from apps.api.compliance.registration_routes import router as dlt_registration_router
    from apps.api.compliance.rights_desk_routes import router as rights_desk_router
    from apps.api.compliance.tenant_erasure_routes import router as tenant_erasure_router
    from apps.api.compliance.whatsapp_optin_routes import (
        admin_router as whatsapp_optin_admin_router,
    )
    from apps.api.compliance.whatsapp_optin_routes import router as whatsapp_optin_router
    from apps.api.copilot.admin_routes import router as admin_copilot_router
    from apps.api.copilot.attachment_routes import admin_router as admin_copilot_uploads_router
    from apps.api.copilot.attachment_routes import router as copilot_uploads_router
    from apps.api.copilot.note_routes import router as copilot_notes_router
    from apps.api.copilot.pin_routes import router as copilot_pins_router
    from apps.api.copilot.plan_routes import router as copilot_plans_router
    from apps.api.copilot.routes import router as copilot_router
    from apps.api.copilot.routine_routes import router as copilot_routines_router
    from apps.api.crm.import_column_routes import router as import_columns_router
    from apps.api.crm.routes import router as crm_router
    from apps.api.crm.stage_routes import router as lead_stages_router
    from apps.api.crm.swipe_routes import router as swipe_router
    from apps.api.first_run.routes import router as first_run_router
    from apps.api.flags.routes import router as feature_flags_router
    from apps.api.follow_ups.campaign_routes import router as campaign_whatsapp_router
    from apps.api.follow_ups.routes import router as follow_ups_router
    from apps.api.forwarding.routes import admin_router as admin_forwarding_router
    from apps.api.forwarding.routes import router as forwarding_router
    from apps.api.go_live.routes import router as go_live_router
    from apps.api.healer.routes import ops_router as ops_healer_router
    from apps.api.healer.routes import public_router as public_status_router
    from apps.api.healer.routes import router as healer_router
    from apps.api.inbound.routes import router as inbound_lines_router
    from apps.api.ingest.policy_routes import router as lead_calling_router
    from apps.api.ingest.routes import router as ingest_router
    from apps.api.ingest.routes import sources_router as lead_sources_router
    from apps.api.insights.routes import router as knowledge_gaps_router
    from apps.api.integrations.routes import router as integrations_router
    from apps.api.kb.routes import router as kb_router
    from apps.api.legal.routes import router as legal_readiness_router
    from apps.api.live.routes import router as live_router
    from apps.api.notifications.push_routes import router as push_router
    from apps.api.notifications.resend_hook_routes import router as resend_hook_router
    from apps.api.notifications.routes import router as notifications_router
    from apps.api.ops.call_service_routes import router as ops_call_service_router
    from apps.api.ops.call_words_routes import router as ops_call_words_router
    from apps.api.ops.carrier_recordings_routes import router as ops_carrier_recordings_router
    from apps.api.ops.config_routes import rate_card_router as ops_rate_card_router
    from apps.api.ops.config_routes import router as ops_config_router
    from apps.api.ops.dashboard_data_use_routes import router as ops_data_use_router
    from apps.api.ops.engine_health_routes import client_router as phone_service_router
    from apps.api.ops.engine_health_routes import router as ops_engine_health_router
    from apps.api.ops.engine_minute_routes import cost_router as ops_cost_attestations_router
    from apps.api.ops.engine_minute_routes import router as ops_engine_minute_prices_router
    from apps.api.ops.engine_setup_routes import router as ops_engine_setup_router
    from apps.api.ops.engine_switch_routes import router as ops_engine_switch_router
    from apps.api.ops.fx_routes import router as ops_fx_router
    from apps.api.ops.hosted_voice_routes import router as ops_hosted_voice_router
    from apps.api.ops.in_call_data_use_routes import router as ops_in_call_data_use_router
    from apps.api.ops.live_apply_routes import router as ops_live_apply_router
    from apps.api.ops.loop_place_routes import router as ops_loop_place_router
    from apps.api.ops.maintenance_routes import client_router as client_maintenance_router
    from apps.api.ops.maintenance_routes import router as ops_maintenance_router
    from apps.api.ops.model_price_routes import (
        embedding_router as ops_embedding_prices_router,
    )
    from apps.api.ops.model_price_routes import inr_llm_router as ops_inr_llm_prices_router
    from apps.api.ops.model_price_routes import router as ops_model_prices_router
    from apps.api.ops.model_price_routes import tts_router as ops_tts_prices_router
    from apps.api.ops.pipecat_cloud_routes import router as ops_pipecat_cloud_router
    from apps.api.ops.routes import router as ops_router
    from apps.api.ops.secret_routes import router as ops_secrets_router
    from apps.api.ops.speak_review_routes import router as ops_speak_review_router
    from apps.api.ops.spoken_style_routes import router as ops_spoken_style_router
    from apps.api.ops.trial_number import router as ops_trial_number_router
    from apps.api.ops.voice_comparison_routes import router as ops_voice_comparison_router
    from apps.api.ops.voice_lines_routes import router as ops_voice_lines_router
    from apps.api.ops.webhook_routes import router as ops_webhook_router
    from apps.api.public_api.routes import router as public_api_router
    from apps.api.quality.routes import router as quality_router
    from apps.api.quality.sampling_routes import router as qa_sampling_router
    from apps.api.security.routes import router as csp_report_router
    from apps.api.teach.rehearse_routes import router as rehearse_router
    from apps.api.teach.routes import router as teach_router
    from apps.api.team_alerts.routes import router as team_alerts_router
    from apps.api.tenancy.business_copy_routes import router as business_copy_router
    from apps.api.tenancy.call_lines_routes import router as call_lines_router
    from apps.api.tenancy.profile_routes import admin_router as business_profile_admin_router
    from apps.api.tenancy.profile_routes import router as business_profile_router
    from apps.api.tenancy.routes import router as tenancy_router
    from apps.api.tenancy.signup_routes import public_router as public_signup_router
    from apps.api.tenancy.signup_routes import router as signup_router
    from apps.api.whatsapp.admin_routes import router as admin_whatsapp_router
    from apps.api.whatsapp.hook_routes import router as whatsapp_hook_router
    from apps.api.whatsapp.routes import router as whatsapp_router
    from apps.api.worker.engine_actions import router as engine_actions_router
    from apps.api.worker.engine_lookups import router as engine_lookups_router
    from apps.api.worker.voice_routes import router as voice_worker_router

    application.include_router(tenancy_router)
    # D-170's first-party authentication. Mounted unconditionally and gated per request by
    # `Settings.first_party_auth_enabled` — a conditionally-mounted router would be
    # invisible to `check_wiring`, absent from the OpenAPI contract, and would answer 404
    # during the one operation where "not switched on yet" and "wrong path" must be
    # distinguishable. Three routers because the two realms are two route trees that share
    # no session logic, and the invitation redemption creates an identity rather than
    # operating on one.
    #
    # NO DEFAULT RESTATED HERE, because the one that was restated was WRONG: this said
    # "(default off)" while `whyb_shared.config` declares `= True` and
    # `authn/routes.py`'s own header says True. It is a KILL SWITCH over the only
    # authentication this product has, not a cutover gate — a deployment that came up with
    # it off would have nobody able to sign in — so a reader who believed this line
    # believed the opposite of the posture. The value lives on the field; `authn/routes.py`
    # argues what it means.
    application.include_router(admin_auth_router)
    application.include_router(client_auth_router)
    application.include_router(invite_router)
    # D-703: self-serve account creation and Google sign-in, client realm only.
    application.include_router(self_serve_auth_router)
    # D-766: an operator's own "Stay signed in" switch, admin realm only.
    application.include_router(stay_signed_in_router)
    # D-976: a client user's own mobile number, client realm only.
    application.include_router(mobile_number_router)
    application.include_router(client_accounts_router)
    application.include_router(admin_router)
    # The ops hold queue. Its own `/v1/admin/compliance/...` prefix rather than a path
    # under `admin_router`: `/v1/admin/tenants/{tenant_id}` would swallow any literal
    # segment added beside it (the hazard `engine_catalogue_router` above calls out), and this is a
    # cross-tenant list, not a tenant's record.
    application.include_router(hold_queue_router)
    # Who may use the console at all — the superadmin tier's own surface. Its own
    # `/v1/admin/operators` prefix for the reason the two above have theirs: it is not a
    # segment under `/v1/admin/tenants/{tenant_id}`, which would swallow any literal
    # beside it, and it is about US rather than about a client.
    application.include_router(operator_router)
    # Buying, linking and releasing a phone number (D-537). Its own
    # `/v1/admin/numbers` prefix for the reason the three above have theirs:
    # `/v1/admin/tenants/{tenant_id}` would swallow a literal `/numbers` beside it,
    # and the inventory search is cross-tenant — it is about the vendor's stock, not
    # about a client. The tenant-scoped operations carry the tenant in their path
    # under this prefix instead.
    application.include_router(number_supply_router)
    application.include_router(engine_retirement_router)
    # The client health board, for the same reason and with the same hazard in mind: it
    # is a cross-tenant exception report, so it gets its own `/v1/admin/client-health`
    # prefix rather than a segment under `/v1/admin/tenants/{tenant_id}`.
    application.include_router(client_health_router)
    application.include_router(billing_admin_router)
    application.include_router(credits_admin_router)
    # D-890: a super admin makes a client account paid without a payment.
    application.include_router(comp_admin_router)
    application.include_router(credit_lots_admin_router)
    # Beside the wallet it deliberately does not touch (D-536): a trial bypasses the credit
    # gate rather than granting credit, so these two routers share a tenant path prefix and
    # nothing else.
    application.include_router(trials_admin_router)
    # The client's Trial panel and its test calls (D-697).
    application.include_router(trial_calls_router)
    application.include_router(prompt_admin_router)
    application.include_router(experiment_router)
    # BEFORE `agents_router`: FastAPI matches in declaration order, and
    # `/v1/agents/{agent_id}` would otherwise swallow `/v1/agents/engine-catalogue` and
    # reject it as a malformed UUID. Same hazard `campaigns/routes.py` calls out for `/numbers`.
    application.include_router(engine_catalogue_router)
    # Before `agents_router`: `/v1/agents/lanes` is a literal path and
    # `/v1/agents/{agent_id}` would swallow it if the parameterised router won.
    application.include_router(publishing_router)
    # Before `agents_router`: the structured-script builder lives under
    # `/v1/agents/{agent_id}/script/...`; mounting it first keeps its literal `script`
    # subsegment from being shadowed by any `/v1/agents/{agent_id}` route.
    application.include_router(script_router)
    # Before `agents_router`, for `script_router`'s reason (D-533): the handover list lives
    # under `/v1/agents/{agent_id}/handoff`, and mounting it first keeps that literal
    # subsegment from being shadowed by any `/v1/agents/{agent_id}` route declared later.
    application.include_router(handoff_router)
    # The client's one business profile, which every agent reads (D-695).
    application.include_router(business_profile_router)
    application.include_router(business_profile_admin_router)
    # A new owner's first agent, "Meet your agent" (D-855).
    application.include_router(first_run_router)
    # After the first payment: the agents' move and the go-live guide (D-859).
    application.include_router(go_live_router)
    # The account's AI-written examples (D-827): the screens' read, and the operator's view.
    application.include_router(business_copy_router)
    application.include_router(business_copy_admin_router)
    application.include_router(agents_router)
    # The ACCOUNT-level model default (D-454). Its own paths (`/v1/organization/...`,
    # `/v1/admin/organizations/...`) collide with nothing above, so mount order is not
    # load-bearing here — unlike `engine_catalogue_router`, whose literal segment lives under
    # `/v1/agents/`.
    application.include_router(llm_defaults_router)
    application.include_router(llm_defaults_admin_router)
    # The pause before replying and the hang-up (D-751): four-segment agent paths and
    # `/v1/organization/...`, so mount order is not load-bearing.
    application.include_router(call_handling_router)
    application.include_router(call_handling_admin_router)
    # Tell my team (D-904): `/v1/team-alerts/...` and a four-segment agent path.
    application.include_router(team_alerts_router)
    # Follow-ups (D-940): `/v1/follow-ups/...`, `/starters` declared before `/{id}`.
    application.include_router(follow_ups_router)
    application.include_router(campaign_whatsapp_router)
    # How a Studio voice sounds (D-843): four- and five-segment agent paths, so mount order
    # is not load-bearing.
    application.include_router(voice_tuning_router)
    application.include_router(first_words_router)
    application.include_router(voice_notes_router)
    application.include_router(voice_tuning_admin_router)
    application.include_router(reply_length_admin_router)
    # A client's calls at once (F7): `/v1/admin/organizations/{id}/call-lines`.
    application.include_router(call_lines_router)
    # D-889: suggested changes to what an agent's calls note.
    application.include_router(lead_suggestions_router)
    application.include_router(lead_suggestions_admin)
    application.include_router(lead_fields_router)
    application.include_router(lead_fields_admin_router)
    application.include_router(job_notes_admin_router)
    application.include_router(call_outcomes_router)
    application.include_router(call_outcomes_agent_router)
    application.include_router(business_type_router)
    application.include_router(campaigns_router)
    application.include_router(campaign_workspace_router)
    application.include_router(campaign_improve_router)
    application.include_router(account_improve_router)
    application.include_router(company_training_router)
    application.include_router(inbound_lines_router)
    # `/v1/numbers` — its own prefix, so nothing above can swallow it. It lives in the
    # campaigns package because that module owns `phone_numbers`.
    application.include_router(own_numbers_router)
    application.include_router(numbers_router)
    application.include_router(new_number_router)
    application.include_router(new_numbers_admin_router)
    # What a number-month costs a client, attested by an operator. Admin realm, its own
    # `/v1/admin/number-pricing` prefix rather than a path under `admin_router`, which owns
    # `/v1/admin/tenants/{tenant_id}` and would swallow a literal segment beside it.
    application.include_router(number_pricing_router)
    application.include_router(crm_router)
    application.include_router(swipe_router)
    application.include_router(lead_stages_router)
    application.include_router(import_columns_router)
    application.include_router(analytics_router)
    application.include_router(readiness_router)
    application.include_router(announcements_router)
    application.include_router(announcements_admin_router)
    application.include_router(notifications_router)
    # Phone alerts (D-1054): this person's devices under the bell's own prefix.
    application.include_router(push_router)
    application.include_router(billing_tiers_router)
    # The call-backs an agent promised on a call (D-514). Its own literal `/v1/callbacks`
    # prefix, which collides with nothing above, so mount order is not load-bearing here.
    # There is no route on it that CREATES one: a call-back exists because a caller asked
    # for it mid-call, through the engine's in-call action (`worker/engine_actions.py`).
    application.include_router(callbacks_router)
    # The engine's in-call actions and caller lookups (D-678), under the literal
    # `/v1/worker` prefix declared in `core.rbac.PUBLIC_PREFIXES`: the engine holds no
    # WHYB Voice session and each request is authenticated per vendor agent.
    application.include_router(engine_actions_router)
    # The caller lookup the same engine asks before its agent answers (D-716).
    application.include_router(engine_lookups_router)
    # Our own call loop's door (D-1097), under the same prefix: it authenticates with its
    # one standing secret, and the call with a claim we signed.
    application.include_router(voice_worker_router)
    # The in-app AI copilot (`apps/api/copilot/`). Its own literal `/v1/copilot` prefix,
    # which collides with nothing above, so mount order is not load-bearing here — unlike
    # `engine_catalogue_router`, whose literal segment lives under `/v1/agents/`.
    #
    # ⚠ **THIS USED TO SAY "CLIENT REALM ONLY", AND THE ADMIN TWIN NOW EXISTS (D-499).**
    # The reason there was none was that the admin realm had no PAYER, not that nobody had
    # written it; `billing/platform_ai.py` and `platform_ai_usage` are that payer, so
    # `copilot/admin_routes.py` mounts beside this one under `/v1/admin/copilot`. Two
    # routes, two realms, two tool arrays, two memories, two ledgers — one service.
    application.include_router(copilot_router)
    application.include_router(admin_copilot_router)
    # The workspace's routines and approval previews, under the same `/v1/copilot` prefix.
    application.include_router(copilot_routines_router)
    application.include_router(copilot_plans_router)
    application.include_router(copilot_pins_router)
    # Pip's notes (D-936): the client panel's and the operator's.
    application.include_router(copilot_notes_router)
    # Files attached to Pip (D-781): declare, finalize, download, remove, both realms.
    application.include_router(copilot_uploads_router)
    application.include_router(admin_copilot_uploads_router)
    # Knowledge gaps — the urgent "what the agents couldn't answer" surface. Its own
    # literal `/v1/knowledge-gaps` prefix collides with nothing above, so mount order is
    # not load-bearing here.
    application.include_router(knowledge_gaps_router)
    application.include_router(kb_router)
    application.include_router(live_router)
    application.include_router(teach_router)
    application.include_router(rehearse_router)
    application.include_router(ingest_router)
    application.include_router(lead_sources_router)
    # A client's plan for calling new leads, and its held-lead queue (D-716).
    application.include_router(lead_calling_router)
    application.include_router(integrations_router)
    # ACTIONS feature: the engine-called in-call execution endpoint + the client-realm
    # Actions tab (credentials, tools, test harness, calendar OAuth).
    application.include_router(actions_router)
    application.include_router(dnc_router)
    # The writer `dnc_list.scope='global'` never had (migration a1c8e40f27b9), and the
    # national preference-scrub record beside it. Both live in the compliance package
    # because that package owns the tables; both carry their own realm prefix —
    # `/v1/ops/dnc/global` for the platform-wide list, and the usual
    # `/v1/admin/tenants/{tenant_id}/...` for the per-tenant scrub.
    application.include_router(global_dnc_router)
    application.include_router(preference_scrub_router)
    # WHYB Voice's filing of the calling numbers clients authorise (D-941 amended).
    application.include_router(a2p_filing_board_router)
    application.include_router(a2p_filing_router)
    application.include_router(subject_export_router)
    # All four `/v1/compliance/...` routers carry literal second segments and none has a
    # `{param}` at that position, so declaration order is not load-bearing between them
    # today — but messaging-consent goes first so that a future
    # `/v1/compliance/{something}` router added below cannot swallow it. FastAPI matches
    # in declaration order (see `engine_catalogue_router` above).
    application.include_router(messaging_consent_router)
    application.include_router(call_consent_router)
    application.include_router(deletion_router)
    # The client's draft of the notice they owe their own CALLERS (D-179,
    # LEGAL-SURFACE F-8). The duty is theirs — they are the Data Fiduciary — but the
    # itemised list Rule 3 asks for is their extraction schema, which only we hold. A
    # literal `/v1/compliance/caller-notice`, declared with the other compliance routers
    # and ordered by the same rule they are.
    application.include_router(caller_notice_router)
    application.include_router(caller_memory_router)
    # The calling-number declaration the dial gate reads (D-941).
    application.include_router(autodialer_notice_router)
    # D-943: the client's rights desk, and the promo check / call purpose reads.
    application.include_router(rights_desk_router)
    application.include_router(call_purpose_router)
    # The admin-realm twin: the END of an engagement rather than one data principal's
    # §12 request, and the only writer `organizations.deleted_at` has (FLOWS §9, D-120).
    application.include_router(tenant_erasure_router)
    # D-538. Mounted beside the erasure router and after `admin_router` for the same
    # reason that one is: `/v1/admin/tenants/{tenant_id}` on `admin_router` would swallow
    # any literal segment declared later, and both of these name their tenant in the path.
    application.include_router(tenant_closure_router)
    application.include_router(campaign_archive_admin_router)
    # D-602. Mounted here for the reason the two above it are: `/v1/admin/tenants/
    # {tenant_id}` lives on `admin_router`, and a router declaring a literal segment after
    # that path parameter must be included AFTER it or the parameterised route swallows
    # the literal. Beside the closure router specifically because both are the operator's
    # half of the same subject — who holds this account, and when it ends.
    application.include_router(tenant_members_router)
    # Readiness and the activity trail for one account. Mounted here for the reason the
    # three above it are: `/v1/admin/tenants/{tenant_id}` lives on `admin_router`, and a
    # router declaring a literal segment after that path parameter must be included AFTER
    # it. Beside the members router because it is the same subject read a different way —
    # what is holding this account, and what has been done to it.
    application.include_router(tenant_account_router)
    application.include_router(dlt_registration_router)
    application.include_router(kyc_router)
    application.include_router(kyc_admin_router)
    application.include_router(call_complaints_admin_router)
    application.include_router(call_complaints_router)
    application.include_router(outbound_pledge_router)
    # The CLIENT's own WhatsApp alert opt-in (FLOWS §6, migration e6b2d94f31a7) and the
    # operator's record of one given during onboarding. Two realms, one ledger: the
    # client half is the owner speaking for themselves, the admin half is an operator
    # recording that they did, with the document to show for it. The admin half carries its own
    # `/v1/admin/tenants/{tenant_id}/...` prefix and lives in the compliance package
    # because that package owns the table.
    application.include_router(whatsapp_optin_router)
    application.include_router(whatsapp_optin_admin_router)
    # Agreements & readiness (migration a9d4e70c31b8): the four published documents this
    # client must accept, plus every organisation-level condition that stops their
    # outbound, in one client-realm read. No admin twin, deliberately — nobody accepts a
    # client's agreements but the client, so there is no operator write to mount and the
    # operator's view of the same conditions is the health board they already have.
    application.include_router(legal_readiness_router)
    # Per-tenant feature flags (SURFACES §1). Its own
    # `/v1/admin/tenants/{tenant_id}/feature-flags` prefix, like every other per-tenant
    # admin surface that owns its own table — the flags package owns `tenant_feature_flags`
    # exactly as the compliance package owns `whatsapp_alert_optin_ledger`.
    application.include_router(feature_flags_router)
    application.include_router(signup_router)
    # The business types every picker renders and the signup terms, read before an account
    # exists.
    application.include_router(public_signup_router)
    # Both are literal paths under `/v1/billing` and neither carries a `{param}` at
    # that position, so declaration order is not load-bearing between them — but caps
    # goes first so that a future `/v1/billing/{something}` router added below cannot
    # swallow it. FastAPI matches in declaration order (see `engine_catalogue_router` above).
    application.include_router(caps_router)
    application.include_router(topups_router)
    # D-707: the monthly platform fee — the client's card and Pay, and the operator's waiver
    # and bank-transfer record. A separate payment; it never touches calling credit.
    application.include_router(platform_fee_router)
    application.include_router(platform_fee_admin_router)
    # The public rate card (D-545): `GET /v1/public/rate-card`, the one unauthenticated
    # read in the API that is not a probe, a webhook or an auth flow. Its own prefix so
    # the RBAC exemption is exactly this surface (`core/rbac.PUBLIC_PREFIXES`).
    application.include_router(public_rate_card_router)
    # The partner programme (D-1055): the public terms beside the rate card, under the same
    # public prefix, and the owner's partner link under `/v1/billing`.
    application.include_router(public_partner_terms_router)
    application.include_router(partner_link_router)
    application.include_router(razorpay_router)
    # The identity-aggregator receiver (D-635), under the `/hooks` public prefix so
    # the RBAC exemption is exactly this surface. Signed over the raw bytes and
    # declared in `scripts/check_public_routes.UNAUTHENTICATED_ROUTES`.
    application.include_router(kyc_webhook_router)
    application.include_router(refund_router)
    # Auto-recharge (client) and the payments page (admin), D-698.
    application.include_router(auto_recharge_router)
    application.include_router(payments_admin_router)
    # The client's own invoice — the same `build_invoice` the admin route serves, in the
    # realm of the persona BRD §51 says pays it. Literal `/v1/billing/invoice`, declared
    # beside the other two `/v1/billing/*` routers for the same reason they are ordered
    # this way: a future `/v1/billing/{something}` router added below cannot swallow it.
    application.include_router(billing_invoice_router)
    # The dashboard-AI allowance and the one thing a client can buy with it (D-127
    # G-3/G-4/G-5). Literal `/v1/billing/ai-quota`, declared with the other `/v1/billing/*`
    # routers and for the same ordering reason they give.
    application.include_router(ai_quota_router)
    # Where every rupee went, per agent and per call (D-12). TWO routers because it is
    # two realms over one computation: the client's is `/v1/billing/spend` and publishes
    # only what they were CHARGED, the admin's is `/v1/admin/spend` + one per tenant and
    # adds what we PAID. Declared with the other `/v1/billing/*` routers for the ordering
    # reason they give.
    application.include_router(billing_spend_router)
    # The statement list and the daily spend series (D-660): literal `/v1/billing/statements`
    # and `/v1/billing/spend/daily`, with the other `/v1/billing/*` routers for their reason.
    application.include_router(billing_history_router)
    application.include_router(spend_admin_router)
    # THE CLIENT'S OWN WALLET (2 Sep 2026): balance, how long it lasts, where it went,
    # the ledger with a receipt per payment, and the payments that failed. Literal
    # `/v1/billing/wallet`, declared with the other `/v1/billing/*` routers for the
    # ordering reason they give. Its permission is `wallet:read`, which — uniquely on
    # this prefix — `staff` holds: the thing that stops a staff member dialling is an
    # empty wallet, and a refusal only the owner can read is a refusal with no words.
    application.include_router(wallet_router)
    # The client's monthly QA report (SURFACES §2 trust surfaces) and OUR weekly 5%
    # spot-check queue (SURFACES §1). Two realms, one control: the report is the claim
    # we make to the client, the queue is the evidence we collect for it.
    application.include_router(quality_router)
    application.include_router(qa_sampling_router)
    application.include_router(ops_router)
    # Platform configuration (PLATFORM-CONFIG §7). Its own router beside the ops
    # switchboard, and its own permission: `ops:manage` is the incident surface, this is
    # change management, and the two are held by different people on purpose.
    # PLANNED MAINTENANCE (D-544). Its own `/v1/ops/maintenance` prefix under the ops
    # tree, which is what keeps it reachable while the platform is shut: `/v1/ops` is in
    # `loadshed.ALWAYS_ALLOWED_PREFIXES`, so the surface that ENDS a maintenance window is
    # never shed by the maintenance window.
    application.include_router(ops_maintenance_router)
    # The client half — one read, behind `org:read`, that the console's banner polls while
    # a window is scheduled or draining. Deliberately NOT exempt from shedding: during an
    # ACTIVE window it answers the same 503 as every other client route, and that refusal
    # is what the lockout page renders from.
    application.include_router(client_maintenance_router)
    application.include_router(ops_config_router)
    # The card the packs are sold at, as a VIEWER — its own prefix because it is not a
    # `Settings` key, and the same module because its margins and its refusals are written
    # there (`ops/config_routes.rate_card_router`).
    application.include_router(ops_rate_card_router)
    # Credentials — its OWN permission (`platform:secrets`), held by fewer people than
    # anything else on this list. No route on it returns plaintext (§7).
    application.include_router(ops_secrets_router)
    # Operator-attested model prices — `platform:config` like the config panel (a price is
    # configuration, not a credential), effective-dated and append-only. What lets a model
    # whose catalogue price is unverified become offerable.
    application.include_router(ops_model_prices_router)
    # The VOICE price attestation. Its own router and its own prefix because it is not a
    # model price, and the same module because it is the same panel and the same act
    # (`ops/model_price_routes.tts_router`).
    application.include_router(ops_tts_prices_router)
    # The RUPEE-billed platform LLM price (Sarvam), on the same panel for the same act.
    application.include_router(ops_inr_llm_prices_router)
    # How far each saved setting has reached the live agents (D-720).
    application.include_router(ops_live_apply_router)
    # Whether the voice engine is answering: the operator panel, and the client read behind
    # the "calls are paused" banner and the paused test-call button.
    application.include_router(ops_engine_health_router)
    application.include_router(ops_engine_switch_router)
    application.include_router(ops_engine_setup_router)
    application.include_router(vendor_deletions_router)
    application.include_router(phone_service_router)
    # The per-minute ENGINE price (D-678): an engine that reports no cost per call is
    # metered only at a rate an operator attested (`billing/engine_minutes.py`).
    application.include_router(ops_engine_minute_prices_router)
    # The gateway's fee on a client top-up and a rented number's rent (D-840), attested
    # beside it.
    application.include_router(ops_cost_attestations_router)
    application.include_router(ops_carrier_recordings_router)
    # Our call loop on Pipecat Cloud: its agent, calls, logs, scaling and secret set.
    application.include_router(ops_loop_place_router)
    application.include_router(ops_pipecat_cloud_router)
    application.include_router(ops_call_service_router)
    application.include_router(ops_webhook_router)
    # Ops > How agents speak (D-744, D-1119, D-1137): the spoken style, the words the checks
    # listen for, the lines callers hear, and the review that walks through them.
    application.include_router(ops_spoken_style_router)
    application.include_router(ops_speak_review_router)
    application.include_router(ops_call_words_router)
    application.include_router(ops_voice_lines_router)
    # The ENCODER price attestation (D-608). Its own router for the voice one's reason and
    # one more of its own: an encoder identifier contains a slash, so its path parameter is
    # a `:path` and cannot share a prefix with `POST /v1/ops/model-prices/{model}`.
    application.include_router(ops_embedding_prices_router)
    # The same panel on an engine that HOSTS its voices (D-687): literal sub-paths only.
    application.include_router(ops_hosted_voice_router)
    application.include_router(ops_voice_comparison_router)
    # Mistakes on real calls (D-949): the owner's list per agent and the operator's board.
    application.include_router(agent_call_mistakes_router)
    application.include_router(ops_call_mistakes_router)
    # Which LLM legs the in-app assistant may run on, and the operator attestation behind it
    # (D-477). Its own router beside the price panel for `model_price_routes.py`'s reason:
    # same realm and permission, different store and a different write shape.
    application.include_router(ops_data_use_router)
    application.include_router(ops_in_call_data_use_router)
    # The exchange rate every dollar of vendor cost is converted at — read-only, and on
    # `platform:config` beside the price panel for the same reason: it is a number that
    # decides money and it is not a credential. There is no write route (`ops/fx_routes.py`
    # argues why); the operator's control is the declared fallback in the config panel.
    application.include_router(ops_fx_router)
    # The shared free-trial number's candidates (D-697).
    application.include_router(ops_trial_number_router)
    # The auto-healer (D-701): the client's incidents, fallback phone and proposals, the
    # operator's playbooks and ledger, and the public status page's one read.
    application.include_router(healer_router)
    application.include_router(ops_healer_router)
    application.include_router(forwarding_router)
    application.include_router(admin_forwarding_router)
    # Clients' own WhatsApp through Meta's Embedded Signup (D-784): the client screen, the
    # operator view, and Meta's signed webhook for every client's account.
    application.include_router(whatsapp_router)
    application.include_router(admin_whatsapp_router)
    application.include_router(whatsapp_hook_router)
    # Resend's signed bounce and complaint webhook (D-1130).
    application.include_router(resend_hook_router)
    application.include_router(public_status_router)
    # The browser-tier CSP violation collector (D-541). Its own literal `/reports/v1`
    # prefix, which collides with nothing above, so mount order is not load-bearing here.
    # It is the one route in this process with NO credential — a browser's reporting agent
    # holds none and can be given none — which is why the prefix is declared in
    # `core.rbac.PUBLIC_PREFIXES` and in `scripts/check_public_routes.UNAUTHENTICATED_ROUTES`
    # with its admission control named, and why it is deliberately absent from
    # `core.loadshed.ALWAYS_ALLOWED_PREFIXES`: telemetry about a refused subresource is the
    # first thing that should be dropped under load, not the last.
    application.include_router(csp_report_router)
    application.include_router(api_keys_router)
    application.include_router(public_api_router)


_mount_routers(app)
# RBAC as a policy registry VALIDATED AT BOOT (BACKEND-PATTERNS §7): every mounted
# route that needs a permission must declare one, asserted at startup rather than
# discovered at first use.
assert_policy_registry_complete(app)
# The feature-flag registry, asserted at the same moment and for the same reason
# (BACKEND-PATTERNS §7): `FlagName` is what `mypy` checks call sites against and `FLAGS`
# is what the console offers, so a name in one and not the other is a flag that is either
# unreachable from code or unsettable from the console.
assert_flag_registry_wellformed()
