import { act } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  CARRIER_BALANCE,
  ENGINE_SWITCH,
  SETUP_AGENTS,
  SETUP_VOICES,
  SWITCH_NUMBERS,
} from "./engineSwitchFixture";
import { OPS_INR_LLM_PRICES } from "./fixtures/opsInrLlmPrices";
import { STYLE_LIST, TELUGU_STYLE } from "./fixtures/spokenStyle";
import { TELUGU_REVIEW } from "./fixtures/speaking";
import { CALL_WORDS } from "./fixtures/callWords";
import { VOICE_LINES } from "./fixtures/voiceLines";
import {
  COMPARISON_ROUNDS,
  COMPARISON_SENTENCES,
  COMPARISON_SETUP,
  COMPARISON_VOICES,
} from "./fixtures/voiceComparison";
import { replyTimeReport } from "./fixtures/replyTimes";
import { pipQualityReport } from "./fixtures/pipQuality";
import { COST_PER_RESULT, COST_PER_RESULT_ROUTE, REPLY_SPEED_FIXTURE } from "./fixtures/proof";
import {
  contactsFixture,
  contactsPath,
  dltRegistrationRoute,
  progressFixture,
  resultsFixture,
  notesFixture,
  scriptVersionsFixture,
  settingsFixture,
  workspaceFixture,
} from "./campaignFixtures";
import { ADMIN_FORWARDING, CODES, READY_TO_FORWARD, SETTLED_TEST, WITH_LINE } from "./fixtures/forwarding";
import { JOURNEYS, newNumber } from "./fixtures/newNumbers";
import { CALLER_QUESTION, FULL_ACCOUNT_IMPROVE, WEEKLY_SUMMARY } from "./fixtures/accountImprove";
import { FULL_DIAGNOSIS, GIVE_TIME_ON } from "./fixtures/diagnosis";

import type { AiQuota } from "@/lib/api/aiQuota";
import type { CallOutcomes } from "@/lib/api/callOutcomes";
import type {
  FollowUpListOut,
  FollowUpOut,
  FollowUpSettings,
  FollowUpStartersOut,
} from "@/lib/api/followUps";
import type { Margin } from "@/lib/api/admin";
import type { HostedVoice } from "@/lib/api/opsHostedVoices";
import type { CallDetail } from "@/lib/api/client";
import AdminLayout from "@/app/admin/layout";
import AcceptInvitationPage from "@/app/(auth)/auth/accept-invitation/page";
import GoogleCallbackPage from "@/app/(auth)/auth/google/callback/page";
import ClientAccountPage from "@/app/(auth)/auth/account/page";
import AdminBootstrapPage from "@/app/(auth)/auth/admin/bootstrap/page";
import AdminForgotPasswordPage from "@/app/(auth)/auth/admin/forgot-password/page";
import AdminSessionPage from "@/app/(auth)/auth/admin/page";
import AdminResetPasswordPage from "@/app/(auth)/auth/admin/reset-password/page";
import AdminFirstPartySignInPage from "@/app/(auth)/auth/admin/sign-in/page";
import ClientForgotPasswordPage from "@/app/(auth)/auth/forgot-password/page";
import ClientResetPasswordPage from "@/app/(auth)/auth/reset-password/page";
import ClientFirstPartySignInPage from "@/app/(auth)/auth/sign-in/page";
import ClientHealthPage from "@/app/admin/health/page";
import ViewAsStartPage from "@/app/admin/view-as/page";
import FleetSpendPage from "@/app/admin/spend/page";
import TenantSpendPage from "@/app/admin/tenants/[tenantId]/spend/page";
import CommercialsPage from "@/app/admin/tenants/[tenantId]/commercials/page";
import TenantCreditsPage from "@/app/admin/tenants/[tenantId]/credits/page";
import TenantNumbersPage from "@/app/admin/tenants/[tenantId]/numbers/page";
import LifecyclePage from "@/app/admin/tenants/[tenantId]/lifecycle/page";
import TenantClosurePage from "@/app/admin/tenants/[tenantId]/closure/page";
import TenantProfilePage from "@/app/admin/tenants/[tenantId]/profile/page";
import TenantLeadDetailsPage from "@/app/admin/tenants/[tenantId]/lead-details/page";
import TenantAgentsPage from "@/app/admin/tenants/[tenantId]/agents/page";
import TenantMembersPage from "@/app/admin/tenants/[tenantId]/members/page";
import HeldAccountsPage from "@/app/admin/holds/page";
import AnnouncementsPage from "@/app/admin/announcements/page";
import KycReviewsPage from "@/app/admin/kyc-reviews/page";
import CallComplaintsPage from "@/app/admin/call-complaints/page";
import CallingNumbersPage from "@/app/admin/calling-numbers/page";
import NewNumbersPage from "@/app/admin/new-numbers/page";
import NewClientPage from "@/app/admin/new/page";
import GlobalDncPage from "@/app/admin/ops/dnc/page";
import OpsAlertsPage from "@/app/admin/ops/alerts/page";
import OpsHealerPage from "@/app/admin/ops/healer/page";
import PaymentsPage from "@/app/admin/payments/page";
import ReplyTimesPage from "@/app/admin/ops/reply-times/page";
import PipQualityPage from "@/app/admin/ops/pip-quality/page";
import CallMistakesPage from "@/app/admin/ops/call-mistakes/page";
import ReplySpeedPage from "@/app/admin/ops/reply-speed/page";
import { DAILY_SUMMARY_PATH } from "@/lib/api/proof";
import { ALERTS_PAGE_READS } from "./fixtures/alertPreferences";
import KitPage from "@/app/admin/ops/kit/page";
import WhatsAppAdminPage from "@/app/admin/ops/whatsapp/page";
import HowAgentsSpeakPage from "@/app/admin/ops/how-agents-speak/page";
import { ReviewScreen } from "@/app/admin/ops/how-agents-speak/review/ReviewScreen";
import VoicesPage from "@/app/admin/ops/voices/page";
import VoiceComparisonPage from "@/app/admin/ops/voice-comparison/page";
import OperatorsPage from "@/app/admin/operators/page";
import OpsConfigPage from "@/app/admin/ops/config/page";
import { OPS_CONFIG_SECTIONS, SELF_SERVE_PRICE_META, control } from "./fixtures/opsConfig";
import OpsPage from "@/app/admin/ops/page";
import AdminClientsPage from "@/app/admin/page";
import AgentPromptPage from "@/app/admin/tenants/[tenantId]/agents/[agentId]/prompt/page";
import FeatureFlagsPage from "@/app/admin/tenants/[tenantId]/feature-flags/page";
import LlmModelPage from "@/app/admin/tenants/[tenantId]/llm-model/page";
import TenantCallHandlingPage from "@/app/admin/tenants/[tenantId]/call-handling/page";
import TenantInvoicePage from "@/app/admin/tenants/[tenantId]/invoice/page";
import { PageTopFrame } from "@/components/console/pageTop";
import TenantKycPage from "@/app/admin/tenants/[tenantId]/kyc/page";
import PreferenceScrubPage from "@/app/admin/tenants/[tenantId]/dnd-scrub/page";
import TenantDetailPage from "@/app/admin/tenants/[tenantId]/page";
import TenantCampaignSetupPage from "@/app/admin/tenants/[tenantId]/campaign-setup/page";
import TenantCampaignsPage from "@/app/admin/tenants/[tenantId]/campaigns/page";
import AgentDetailPage from "@/app/c/[slug]/agents/[agentId]/page";
import NewAgentPage from "@/app/c/[slug]/agents/new/page";
import FirstAgentPage from "@/app/c/[slug]/agents/first/page";
import GoLivePage from "@/app/c/[slug]/go-live/page";
import AgentsPage from "@/app/c/[slug]/agents/page";
import AiAssistPage from "@/app/c/[slug]/ai-assist/page";
import AttentionPage from "@/app/c/[slug]/attention/page";
import ImprovePage from "@/app/c/[slug]/improve/page";
import HelpIndexPage from "@/app/c/[slug]/help/page";
import HelpTopicPage from "@/app/c/[slug]/help/[topic]/page";
import CallDetailPage from "@/app/c/[slug]/calls/[callId]/page";
import CallsPage from "@/app/c/[slug]/calls/page";
import CampaignPage from "@/app/c/[slug]/campaigns/[campaignId]/page";
import EditCampaignPage from "@/app/c/[slug]/campaigns/[campaignId]/edit/page";
import NewCampaignPage from "@/app/c/[slug]/campaigns/new/page";
import CampaignsPage from "@/app/c/[slug]/campaigns/page";
import LineCallersPage from "@/app/c/[slug]/inbound/[lineId]/callers/page";
import InboundLinePage from "@/app/c/[slug]/inbound/[lineId]/page";
import InboundPage from "@/app/c/[slug]/inbound/page";
import type { InboundLine } from "@/lib/api/inboundLines";
import { EMPTY_SCRIPT } from "@/lib/api/script";
import DataRightsPage from "@/app/c/[slug]/data-rights/page";
import BreachPlaybookPage from "@/app/c/[slug]/breach-playbook/page";
import CallerNoticePage from "@/app/c/[slug]/caller-notice/page";
import CallbacksPage from "@/app/c/[slug]/callbacks/page";
import MakeCallPage from "@/app/c/[slug]/make-a-call/page";
import FollowUpsPage from "@/app/c/[slug]/follow-ups/page";
import FollowUpPage from "@/app/c/[slug]/follow-ups/[followUpId]/page";
import AssistantPage from "@/app/c/[slug]/assistant/page";
import AdminAssistantPage from "@/app/admin/assistant/page";
import PhoneNumberPage from "@/app/c/[slug]/phone-number/page";
import DoNotCallPage from "@/app/c/[slug]/do-not-call/page";
import IntegrationsPage from "@/app/c/[slug]/integrations/page";
import DevelopersPage from "@/app/c/[slug]/integrations/developers/page";
import type { ApiActivity, ApiKeys } from "@/app/c/[slug]/integrations/developers/api";
import LeadSourcesPage from "@/app/c/[slug]/lead-sources/page";
import KnowledgePage from "@/app/c/[slug]/knowledge/page";
import LeadDetailPage from "@/app/c/[slug]/leads/[leadId]/page";
import LeadsPage from "@/app/c/[slug]/leads/page";
import MessagingConsentPage from "@/app/c/[slug]/messaging-consent/page";
import ClientRealmLayout from "@/app/c/[slug]/layout";
import DashboardPage from "@/app/c/[slug]/page";
import PerformancePage from "@/app/c/[slug]/performance/page";
import QualityPage from "@/app/c/[slug]/quality/page";
import EngineSetupPage from "@/app/admin/ops/engine/[engine]/page";
import EngineSwitchPage from "@/app/admin/ops/engine/page";
import MaintenancePage from "@/app/admin/ops/maintenance/page";
import QaSamplingPage from "@/app/admin/qa-sampling/page";
import QaSampleReviewPage from "@/app/admin/qa-sampling/[sampleId]/page";
import AlertsPage from "@/app/c/[slug]/settings/alerts/page";
import LineProtectionPage from "@/app/c/[slug]/settings/line-protection/page";
import CallNoticesPage from "@/app/c/[slug]/settings/call-notices/page";
import ExistingNumberPage from "@/app/c/[slug]/phone-number/existing-number/page";
import BusinessProfilePage from "@/app/c/[slug]/settings/business/page";
import LeadDetailsPage from "@/app/c/[slug]/settings/lead-details/page";
import ClientLlmModelPage from "@/app/c/[slug]/settings/models/page";
import TeamPage from "@/app/c/[slug]/settings/team/page";
import BillingPage from "@/app/c/[slug]/billing/page";
import AgreementsPage from "@/app/c/[slug]/agreements/page";
import VerifyBusinessPage from "@/app/c/[slug]/verify-business/page";
import InvitePage from "@/app/invite/page";
import OAuthCallbackPage from "@/app/oauth/callback/[provider]/page";
import LegalDocumentRoute from "@/app/legal/[slug]/page";
import LegalIndexPage from "@/app/legal/page";
import IndustriesPage from "@/app/industries/page";
import PricingPage from "@/app/pricing/page";
import StatusPage from "@/app/status/page";
import ResourcesPage from "@/app/resources/page";
import AtAGlancePage from "@/app/(public)/at-a-glance/page";
import BusinessTypesPage from "@/app/(public)/business-types/page";
import ComparePage from "@/app/(public)/compare/[slug]/page";
import PublicDevelopersPage from "@/app/(public)/developers/page";
import JobCampaignsPage from "@/app/(public)/jobs/campaigns/page";
import JobLeadCallPage from "@/app/(public)/jobs/lead-call/page";
import JobMissedCallPage from "@/app/(public)/jobs/missed-call-call-back/page";
import JobReceptionistPage from "@/app/(public)/jobs/receptionist/page";
import JobRemindersPage from "@/app/(public)/jobs/reminders/page";
import TeluguPage from "@/app/(public)/telugu/page";
import TrustPage from "@/app/(public)/trust/page";
import PartnersPage from "@/app/partners/page";
import RoiPage from "@/app/roi/page";
import SecurityPage from "@/app/security/page";
import SolutionsPage from "@/app/solutions/page";
import WhyWhybPage from "@/app/why-whyb-voice/page";
import Home from "@/app/page";
import ClientConsoleJunction from "@/app/c/page";
import TenantActivityPage from "@/app/admin/tenants/[tenantId]/activity/page";
import TenantReadinessPage from "@/app/admin/tenants/[tenantId]/readiness/page";
import TenantLayout from "@/app/admin/tenants/[tenantId]/layout";
import SignupPage from "@/app/signup/page";

import {
  KNOWN_A11Y_EXEMPTIONS,
  UNSWEPT_SCREENS,
  expectNoA11yViolations,
  routePagesOnDisk,
  staleExemptions,
} from "./a11y";
import { renderAdminRoute } from "./adminRoute";
import { hubUsageIdle } from "./billingHub";
import { workspaceRoutes } from "./copilotWorkspaceFixture";
import { addDays, todayIST } from "@/components/arc/ist-dates";
import { noReply, problem, renderClientPage, type Routes } from "./harness";
import { ADMIN_WHATSAPP, WHATSAPP_OFF_ROUTES } from "./fixtures/whatsapp";
import { adminBusinessProfileFixture, businessProfileFixture } from "./businessProfileFixture";
import { RATE_CARD_ROUTES } from "./fixtures/rateCard";
import { LEAD_CALLING_ROUTES } from "./fixtures/leadCalling";
import {
  LANES,
  NO_MAINTENANCE,
  activeTrialBlock,
  prepaidWallet,
  LIVE_CALLS_PATH,
  NOTIFICATIONS_PATH,
  OWN_NUMBERS_OFF,
  OWN_NUMBERS_STATUS_PATH,
  clientLlmTiers,
  adminOverviewSummaryReads,
  LEAD_FIELDS_CORE_ONLY,
  AGENT_SPEND_PATH,
  callLinesRoute,
  CALL_HANDLING_BOUNDS as SHARED_CALL_HANDLING_BOUNDS,
  agentReplyLength,
  agentPromptLayers,
  organizationCallHandling,
  teamAlertReads,
  jobTeamAlert,
  VOICE_EFFECTIVE_DEFAULTS,
  VOICE_ORGANIZATION_NONE,
  GIVE_CALLERS_TIME,
  VOICE_OWN_NONE,
  VOICE_SOURCES_PLATFORM,
  clientVoiceTuning,
  agentJobs,
  agentReadiness,
  NO_ACCOUNT_READINESS,
  ROSTER_READINESS_PATH,
} from "./fixtures/sharedReads";
import { operatorEngineCatalogue } from "./fixtures/engineCatalogue";

/**
 * The accessibility gate, over every screen the router serves.
 *
 * See `tests/a11y.ts` for why axe-core is used directly, what the exemption tables mean,
 * and — importantly — what this gate CANNOT see. A green run here is a statement about
 * the machine-checkable third of WCAG, not a claim that the console is accessible.
 *
 * ## Why a dedicated sweep, rather than scanning inside the harness
 *
 * The tempting design is to run axe from `renderClientPage`/`renderAdminPage` so all 266
 * existing renders are covered for free. Rejected for two reasons. `renderAdminPage` is
 * SYNCHRONOUS and `axe.run` is not, so it would have to become async and 97 call sites
 * across 8 files would change — churn with no assertion added. And most of those 266
 * renders are of empty, loading or error states, which is not where the barriers are: a
 * table with no rows has no unlabelled header. The screens below are rendered POPULATED,
 * which is the state a client actually uses and the state where axe has something to say.
 *
 * The cost of a hand-written sweep is that it falls behind the router. That is what
 * `the sweep covers every screen the router serves` below exists to prevent — it reads
 * `src/app` off disk, so a new `page.tsx` fails this file until it is either swept or
 * given a reason in `UNSWEPT_SCREENS`.
 */

const ORG = { id: "o1", name: "Sri Clinic", slug: "acme", status: "active" };

/** D-751, F3, F9: the bounds every call handling read carries (`fixtures/sharedReads`). */
const CALL_HANDLING_BOUNDS = SHARED_CALL_HANDLING_BOUNDS;

/** An agent with its own pause and the hang-up switched OFF, so the quiet notice renders. */
const AGENT_CALL_HANDLING = {
  agent_id: "agent-1",
  turn_silence_ms: 700,
  turn_silence_ms_effective: 700,
  turn_silence_source: "agent",
  end_call_on_finish: false,
  end_call_on_finish_effective: false,
  end_call_on_finish_source: "agent",
  organization_turn_silence_ms: 500,
  organization_end_call_on_finish: null,
  opening_waits_for_caller: true,
  ...VOICE_OWN_NONE,
  ...VOICE_EFFECTIVE_DEFAULTS,
  ...VOICE_SOURCES_PLATFORM,
  ...VOICE_ORGANIZATION_NONE,
  bounds: CALL_HANDLING_BOUNDS,
  give_callers_time: GIVE_CALLERS_TIME,
};

/** An owner: the role that can see the most, and therefore renders the most markup. */
/**
 * A STOPPED wallet — the state of `/c/<slug>/credits` that renders the most markup: the
 * alert banner, the runway sentence, the full drawdown and the ledger beneath it. The
 * healthy state renders a strict subset of it, which is the same rule the agreements and
 * AI-help entries in this file are fixtured by.
 */
const WALLET_STOPPED = {
  tenant_id: "00000000-0000-0000-0000-0000000000aa",
  prepaid: true,
  balance_inr: "0.00",
  is_low: true,
  low_balance_threshold_inr: "200.00",
  outbound_stopped: true,
  runway: {
    basis: "empty",
    days: null,
    daily_burn_inr: "340.00",
    history_days: 30,
    beyond_horizon: false,
    window_days: 30,
    min_history_days: 7,
    max_days: 365,
  },
  minutes_left: 0,
  drawdown: {
    calls_inr: "8400.00",
    ai_assist_inr: "300.00",
    adjustments_inr: "0.00",
    spent_inr: "8700.00",
    added_inr: "8700.00",
    refunded_inr: "0.00",
  },
};

const WALLET_LEDGER = {
  entries: [
    {
      id: "11111111-1111-4111-8111-111111111111",
      delta_inr: "-42.50",
      reason: "usage",
      ref: "call:9",
      balance_after_inr: "0.00",
      occurred_at: "2026-08-30T09:00:00Z",
      payment_ref: null,
    },
    {
      id: "22222222-2222-4222-8222-222222222222",
      delta_inr: "2500.00",
      reason: "topup",
      ref: "pay_a1b2c3",
      balance_after_inr: "2542.50",
      occurred_at: "2026-08-01T09:00:00Z",
      payment_ref: "pay_a1b2c3",
    },
  ],
  payments: [
    {
      payment_ref: "pay_a1b2c3",
      credited_inr: "2500.00",
      refundable_inr: "2500.00",
      entries: 1,
      first_at: "2026-08-01T09:00:00Z",
    },
  ],
};

/** One attempt that never finished, so the panel above the top-up controls renders. */
const WALLET_ATTEMPTS = [
  {
    id: "33333333-3333-4333-8333-333333333333",
    receipt: "WHV-2608-0007",
    amount_inr: "2500.00",
    pack_id: null,
    outcome: "failed",
    started_at: "2026-08-30T10:00:00Z",
  },
];

// SYNTHETIC, and deliberately not the real ladder: the list rate here is ₹8.00 and the
// catalogue's is ₹5.00, so these amounts, bonuses and talk times are internally
// consistent test data rather than packs we sell. The real rungs are pinned in
// `tests/credit_packs_test.py`; a fixture that tracked them would break on every
// repricing while proving nothing this file is about (D-526).
const CREDIT_PACKS = {
  list_rate_inr_per_min: "8.00",
  packs: [
    {
      pack_id: "starter",
      amount_inr: "1000.00",
      paid_credits: "1000.00",
      bonus_credits: "0.00",
      total_credits: "1000.00",
      bonus_pct: "0",
      effective_rate_inr_per_min: "8.00",
      talk_time_minutes: 125,
      best_value: false,
    },
    {
      pack_id: "growth",
      amount_inr: "5000.00",
      paid_credits: "5000.00",
      bonus_credits: "400.00",
      total_credits: "5400.00",
      bonus_pct: "8",
      effective_rate_inr_per_min: "7.41",
      talk_time_minutes: 675,
      best_value: true,
    },
  ],
};

/** A shop with one agent on its standard details (founder decision 15). */
const LEAD_FIELDS = {
  business_type: "retail",
  business_type_label: "Shop, food or produce",
  core_fields: [
    { key: "name", label: "Name", type: "text" as const, reason: "", required: false, enum_values: null },
    { key: "need", label: "What they want", type: "text" as const, reason: "", required: false, enum_values: null },
  ],
  need_key: "need",
  standard_fields: [
    { key: "product", label: "Product", type: "text" as const, reason: "", required: true, enum_values: null },
  ],
  has_standard_set: true,
  starting_fields: [
    { key: "product", label: "Product", type: "text" as const, reason: "", required: true, enum_values: null },
  ],
  draft: null,
  can_draft: false,
  jobs: [
    {
      kind: "line" as const,
      id: "l1",
      name: "Shop counter",
      status: "live",
      live: true,
      agent_id: "a1",
      agent_name: "Anjali",
      fields: [
        { key: "product", label: "Product", type: "text" as const, reason: "", required: true, enum_values: null },
      ],
      digest: "d1",
      untouched: true,
    },
  ],
};

/** One line's What it notes, as the Lead details card reads it. */
const LINE_NOTES = {
  agent_id: "a1",
  agent_name: "Anjali",
  fields: LEAD_FIELDS.jobs[0].fields,
  core_fields: LEAD_FIELDS.core_fields,
  digest: "d1",
  applied_now: true,
};

const ME = {
  user_id: "u1",
  realm: "client",
  role: "owner",
  permissions: [
    "calls:read",
    "calls:read_raw",
    "leads:read",
    "leads:write",
    "leads:dispatch",
    "campaigns:read",
    "campaigns:write",
    "kb:read",
    "kb:write",
    "billing:read",
    // The wallet read every client role holds, `staff` included — `/c/<slug>/credits`
    // refuses without it, and a swept refusal is a sweep of a RestrictionNote rather
    // than of the screen.
    "wallet:read",
    "members:read",
    "members:write",
    "dnc:read",
    "dnc:write",
    // The integrations and lead-source screens gate their writes on `org:manage` and
    // their reads on `org:read`; an owner holds both, and without them those two screens
    // would be swept in their read-only costume — fewer controls, fewer chances to find a
    // defect, which is the opposite of what this sweep is for.
    "org:read",
    "org:manage",
    "agents:read",
  ],
  impersonating: false,
  organization: ORG,
};

const ADMIN_ME = {
  user_id: "admin-1",
  realm: "admin",
  role: "superadmin",
  permissions: ["admin:read", "admin:write"],
  impersonating: false,
};

/*
 * A settings-layout screen mounts ONE section, chosen by `?section=` (D-657), so a screen
 * entry may name the search it is rendered under; the mock below hands it to
 * `useSearchParams`. Every other entry renders with no search, exactly as before.
 */
const nav = vi.hoisted(() => ({ params: new URLSearchParams() }));
vi.mock("next/navigation", () => ({
  useSearchParams: () => nav.params,
  usePathname: () => "/",
  useRouter: () => ({
    push: vi.fn(),
    replace: vi.fn(),
    refresh: vi.fn(),
    back: vi.fn(),
    forward: vi.fn(),
    prefetch: vi.fn(),
  }),
}));

/** One screen under test: what to render, and the wire it renders from. */
interface Screen {
  /** The route path, as `routePagesOnDisk` reports it — the coverage guard's key. */
  file: string;
  /** The search it renders under, for a screen whose sections live in the URL. */
  search?: string;
  realm: "client" | "admin";
  element: () => React.ReactElement;
  routes: Routes;
}

/**
 * A live session row, as `GET /v1/auth/{realm}/session` answers it (D-174).
 *
 * Ids and state, with no email address — `SessionOut` in `apps/api/authn/routes.py`
 * deliberately carries none, and a fixture that invented one would be a fixture the
 * screens could accidentally learn to read.
 */
const ADMIN_SESSION_ROW = {
  realm: "admin",
  subject_id: "0192f0aa-0000-7000-8000-0000000000a1",
  mfa_complete: true,
  email_verified: true,
  idle_timeout_seconds: 30 * 60,
  stay_signed_in: false,
};

const CLIENT_SESSION_ROW = {
  realm: "client",
  subject_id: "0192f0aa-0000-7000-8000-0000000000c1",
  mfa_complete: true,
  email_verified: true,
  idle_timeout_seconds: 12 * 60 * 60,
  stay_signed_in: false,
};

/** The one refusal that means "there is no session here" — never `invalid_credentials`. */
const UNAUTHORIZED_SESSION = problem(401, {
  type: "urn:whyb:auth/unauthorized",
  title: "Unauthorized",
  detail: "Your session is not valid.",
  kind: "auth",
});

/**
 * Put a link token in the URL the way an emailed link does, then render.
 *
 * `useLinkToken` reads `location.search` in an effect and strips the parameter with
 * `history.replaceState`; jsdom implements both, so this is the real path rather than a
 * mock of it. The value is nonsense on purpose — nothing here submits it.
 */
function withLinkToken(
  path: string,
  element: React.ReactElement,
): React.ReactElement {
  window.history.replaceState(null, "", `${path}?token=a11y-sweep-token`);
  return element;
}

/** The invoice screens ask for the CURRENT IST month, so the fixture key must follow it. */
const IST_MONTH = new Date()
  .toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" })
  .slice(0, 7);

/**
 * A month with money in it, in BOTH realms — the client's half and the operator's.
 *
 * POPULATED and NOT balanced on purpose: `itemised_charge_inr` is deliberately less than
 * `period_charge_inr` with a `residual_reason` beside it, because the residual panel is
 * markup this sweep would otherwise never see — it renders only when the server says
 * there is something to explain.
 *
 * The client fixture carries NO cost or margin field, and that is not an omission: the
 * response model declares none (`spend_routes.SpendOut`), and a fixture that invented one
 * would be a fixture the screen could accidentally learn to read.
 */
const SPEND = {
  month: IST_MONTH,
  charge_basis: "allocated",
  calls: 2,
  minutes_used: "18.5000",
  retainer_inr: "4999.00",
  period_charge_inr: "1250.00",
  itemised_charge_inr: "1200.00",
  itemisation_residual_inr: "50.00",
  residual_reason: "no_billable_minutes",
  by_agent: [
    {
      agent_id: "agent-1",
      agent_name: "Front desk",
      calls: 2,
      minutes: "18.5000",
      charged_inr: "1200.00",
    },
  ],
  top_calls: [
    {
      call_id: "c1",
      agent_id: "agent-1",
      agent_name: "Front desk",
      started_at: "2026-08-12T09:00:00Z",
      direction: "inbound",
      minutes: "12.0000",
      charged_inr: "900.00",
    },
  ],
  top_calls_truncated: false,
};

/** The operator's half of the same month: both directions, and the currency caveat. */
const TENANT_SPEND = {
  ...SPEND,
  plan_tier: "managed",
  revenue_inr: "6249.00",
  cost_inr: "2100.00",
  margin_inr: "4149.00",
  margin_pct: "66.40",
  legs_unpriced: 0,
  trial_cost_inr: "0.00",
  trial_in_month: false,
  paid_cost_inr: "2100.00",
  paid_margin_inr: "4149.00",
  paid_margin_pct: "66.40",
  trial_calls: 0,
  trial_minutes: "0.00",
  cost_currency: "INR",
  cost_currency_stated: false,
  unattributed: { minutes: "0.0000", cost_inr: "120.00" },
  by_unit: [{ unit_type: "telephony_s", qty: "1110", cost_inr: "480.00" }],
  by_agent: [
    {
      ...SPEND.by_agent[0],
      cost_inr: "700.00",
      margin_inr: "500.00",
      cost_currency_assumed: true,
      trial_cost_inr: "0.00",
      paid_margin_inr: "500.00",
    },
  ],
  top_calls: [
    {
      ...SPEND.top_calls[0],
      cost_inr: "540.00",
      margin_inr: "360.00",
      cost_currency_assumed: true,
      trial_covered: false,
    },
  ],
};

/** The fleet board, with one client LOSING money so the marked row is swept too. */
/**
 * `GET /v1/admin/spend/tts-speaking-rate` in the MEASURED state — the branch with the most
 * markup (a definition list of three rates). The unmeasured branch is a sentence.
 */
const TTS_SPEAKING_RATE = {
  measured: true,
  calls: 41,
  clients: 2,
  minimum_calls: 20,
  reason: null,
  p50: { chars_per_minute: "412.0000", tts_inr_per_minute: "1.1124" },
  p95: { chars_per_minute: "688.5000", tts_inr_per_minute: "1.8590" },
  pooled: { chars_per_minute: "437.1429", tts_inr_per_minute: "1.1803" },
  assumed_low: { chars_per_minute: "360.0000", tts_inr_per_minute: "0.9720" },
  assumed_high: { chars_per_minute: "540.0000", tts_inr_per_minute: "1.4580" },
  tts_inr_per_10k_chars: "27.0000",
  // BOTH vendors, in the two states this strip renders: one with an attested price (so the
  // ₹/min line renders) and one without (so the "cannot be sold" sentence does). Required
  // on `TtsSpeakingRateOut` since D-547.
  by_provider: [
    {
      provider: "sarvam",
      tier_label: "Clear",
      price_attested: true,
      inr_per_1k_chars: "2.7000",
      pooled_inr_per_minute: "1.1803",
    },
    {
      provider: "cartesia",
      tier_label: "Studio",
      price_attested: false,
      inr_per_1k_chars: null,
      pooled_inr_per_minute: null,
    },
  ],
};

const FLEET_SPEND = {
  // The POPULATED vendor card, because this file exists to sweep the state that renders the
  // most markup: a plan fee, an attribution against it and the allotment nobody used. The
  // empty-list branch is a paragraph and has nothing for axe to find.
  tts_plan: [
    {
      provider: "cartesia",
      tier_label: "Studio",
      month: IST_MONTH,
      plan_inr: "4312.00",
      attributed_inr: "1180.50",
      unused_inr: "3131.50",
      chars: "342180",
      inr_per_1k_chars: "3.4496",
    },
  ],
  month: IST_MONTH,
  clients: 2,
  revenue_inr: "6249.00",
  cost_inr: "7100.00",
  margin_inr: "-851.00",
  margin_pct: null,
  ai_absorbed_inr: "0.81",
  absorbed_other_inr: "0.00",
  legs_unpriced: 0,
  trial_cost_inr: "0.00",
  paid_cost_inr: "7100.00",
  paid_margin_inr: "-851.00",
  paid_margin_pct: null,
  tenants: [
    {
      tenant_id: "t2",
      name: "Vasavi Dental",
      slug: "vasavi",
      plan_tier: "prepaid",
      minutes_used: "40.0000",
      calls: 9,
      revenue_inr: "0.00",
      cost_inr: "5000.00",
      margin_inr: "-5000.00",
      margin_pct: null,
      ai_absorbed_inr: "0.81",
      ai_requests: 3,
      absorbed_other_inr: "0.00",
      legs_unpriced: 0,
      trial_cost_inr: "0.00",
      trial_in_month: false,
      paid_cost_inr: "5000.00",
      paid_margin_inr: "-5000.00",
      paid_margin_pct: null,
    },
    {
      tenant_id: "t1",
      name: "Sri Traders",
      slug: "sri-traders",
      plan_tier: "managed",
      minutes_used: "18.5000",
      calls: 2,
      revenue_inr: "6249.00",
      cost_inr: "2100.00",
      margin_inr: "4149.00",
      margin_pct: "66.40",
      ai_absorbed_inr: "0.00",
      ai_requests: 0,
      absorbed_other_inr: "0.00",
      legs_unpriced: 0,
      trial_cost_inr: "0.00",
      trial_in_month: false,
      paid_cost_inr: "2100.00",
      paid_margin_inr: "4149.00",
      paid_margin_pct: "66.40",
    },
  ],
};

/**
 * One invoice fixture for BOTH realms, because there is one document: the admin screen
 * and the client screen render the same `components/invoiceDocument.tsx`. A configured,
 * GST-registered supply, so the sweep sees the fullest markup — identity block, place of
 * supply, per-line SAC and a tax head — rather than an unregistered invoice's shorter sheet.
 */
const INVOICE = {
  invoice_number: "WHV-202608-0192f0aa",
  month: IST_MONTH,
  generated_at: "2026-08-13T04:30:00Z",
  issued_at: null,
  document_type: "tax_invoice",
  document_blockers: [],
  supplier: {
    legal_name: "WHYB Voice",
    address: "Plot 42, Madhapur, Hyderabad 500081",
    gstin: "36AABCC1234D1Z5",
    state_name: "Telangana",
    sac: "998315",
  },
  organization: {
    id: "t1",
    name: "Sri Traders",
    billing_email: "accounts@example.com",
    gstin: "29AAACR5055K1Z6",
    state_name: "Karnataka",
  },
  place_of_supply: {
    state_code: "29",
    state_name: "Karnataka",
    supply_type: "interstate",
    basis:
      "Location of the recipient, a registered person (IGST Act s.12(2)(a)).",
  },
  line_items: [
    {
      description: "Monthly plan fee",
      qty: "1",
      unit_inr: "9999.00",
      amount_inr: "9999.00",
      sac: "998315",
    },
  ],
  subtotal_inr: "9999.00",
  gst_inr: "1799.82",
  gst_rate_pct: "18",
  tax_components: [{ label: "IGST", rate_pct: "18", amount_inr: "1799.82" }],
  total_inr: "11798.82",
  usage: { calls: 412, included_minutes: 500, minutes_used: "120.5" },
};

const slug = Promise.resolve({ slug: "acme" });
const tenant = Promise.resolve({ tenantId: "t1" });

/**
 * Fixtures below are POPULATED on purpose, and are about MARKUP rather than business
 * truth: a table needs rows before it can have a header defect, a form needs fields
 * before a label can be missing. The exact figures are asserted by the 43 behavioural
 * test files; here they only have to make the real branch render, which
 * `assertScreenRendered` enforces.
 */
const CALL = {
  id: "c1",
  campaign: null,
  inbound_line: { id: "line-1", name: "Front desk" },
  agent_id: "a1",
  agent_name: "Reception",
  // `as const` so the literal survives into `satisfies CallDetail` below: a widened
  // `string` is not the closed union the wire declares.
  direction: "inbound" as const,
  status: "completed",
  caller_e164: "+919876543210",
  started_at: "2026-08-13T04:30:00Z",
  duration_s: 92,
  outcome_tag: "call_back_booked" as const,
  sentiment: "positive",
  summary: "Caller asked for a Tuesday slot.",
  lead_id: "lead-a",
};

const AGENT = {
  id: "agent-1",
  name: "Front desk",
  published: true,
  status: "live",
  direction: "outbound",
  language: "te-IN",
  reply_languages: ["te-IN"],
  disclosure_line:
    "Namaskaram, this is an AI assistant calling for Sri Clinic.",
  // D-163: the two notices this agent volunteers, and the switch on each. Both ON, which
  // is what a new agent is born with — and the switches are the one pair of interactive
  // controls on the client agents screen, so they are exactly what this scan is for.
  ai_disclosure_line:
    "Namaskaram, this is an AI assistant calling for Sri Clinic.",
  ai_disclosure_enabled: true,
  recording_notice_line: "This call is being recorded.",
  caller_memory_notice_line: "I keep a short note of what you ask about.",
  caller_memory_enabled: false,
  caller_memory_available: true,
  recording_notice_enabled: true,
  opening_line:
    "Namaskaram, this is an AI assistant calling for Sri Clinic. This call is being recorded.",
  // D-708: the script's opening line, and what callers hear first (it, then the notices, D-861).
  script_opening_line: "How can I help you today?",
  first_words:
    "How can I help you today? Namaskaram, this is an AI assistant calling for Sri Clinic. This call is being recorded.",
  truthful_answer_rule:
    "Whatever these settings say, the agent always answers honestly when a caller asks.",
  // D-440 widened `AgentOut`: when it was retired (NULL until it is) and how many lines it
  // answers in parallel. Both are REQUIRED on the wire.
  archived_at: null,
  inbound_number_count: 2,
  // D-680: the agent's AI model as the TIER a client reads, never a model id.
  llm_tier: null,
  llm_tier_effective: "standard",
  llm_tier_label: "Standard",
  llm_tier_source: "platform",
  llm_surcharged: false,
  extraction_fields: [
    { key: "name", label: "Name", type: "string", required: true },
  ],
};

/** A retired agent, so the roster sweep covers the archive section as well as the roster. */
const ARCHIVED_AGENT = {
  ...AGENT,
  id: "agent-old",
  name: "Old receptionist",
  status: "archived",
  archived_at: "2026-07-02T09:30:00Z",
  published: false,
  inbound_number_count: 0,
};

/** One agent's activity, for the roster's second line. */
const AGENT_STATS = [
  {
    agent_id: "agent-1",
    status: "live",
    calls_total: 412,
    calls_inbound: 400,
    calls_outbound: 12,
    calls_connected: 380,
    outcomes: { appointment_booked: 120 },
    last_call_at: "2026-08-20T11:05:00Z",
  },
];

/** One question to answer with a grounded draft (D-893), for the Training tab's list. */
const TEACH_QUESTION = {
  key: "root_canal",
  question: "Do you do root canal treatment?",
  topic: "Root canal treatment",
  why: "callers",
  callers: 3,
  times: 5,
  agent_ids: ["agent-1"],
  latest_call_id: "0192f0aa-5555-7000-8000-0000000ca111",
  latest_at: "2026-08-13T04:30:00Z",
  example: "Do you do root canal treatment?",
  draft: "Yes, Dr. Rao does root canals on weekdays.",
  draft_source_kind: "profile",
  draft_source_label: "Your business profile",
  drafting: false,
};

/** Mistakes on real calls (D-949), one in each state, for the Training tab's card. */
const AGENT_MISTAKE = {
  kind: "said_again",
  label: "Said the same line again",
  instead: "With no clear reply, ask once in other words, then offer the next step.",
  calls: 3,
  calls_since_fix: 1,
  last_seen_at: "2026-08-13T04:30:00Z",
  last_call_id: "0192f0aa-5555-7000-8000-0000000ca111",
  fixed_at: "2026-08-10T04:30:00Z",
  state: "back",
} as const;
const AGENT_MISTAKES = {
  shown: 3,
  window_days: 30,
  items: [
    AGENT_MISTAKE,
    { ...AGENT_MISTAKE, kind: "asked_again", label: "Asked the same question again, word for word", calls_since_fix: 0, fixed_at: null, state: "fixing" },
    { ...AGENT_MISTAKE, kind: "opened_again", label: "Greeted the caller again in the middle of the call", calls: 1, calls_since_fix: 0, state: "fixed" },
  ],
};

/**
 * One OPEN knowledge gap — a question a live agent could not answer, found from a redacted
 * transcript. Populated so the dashboard's "Next steps" row and its link render rather
 * than its empty state.
 */
const KNOWLEDGE_GAP = {
  id: "0192f0aa-5555-7000-8000-000000000001",
  agent_id: "agent-1",
  agent_name: "Front desk",
  call_count: 3,
  example_answer:
    "I'm not certain about that — let me have the team call you back.",
  example_question: "Do you do root canal treatment?",
  first_seen_at: "2026-08-10T06:00:00Z",
  last_seen_at: "2026-08-13T04:30:00Z",
  occurrence_count: 5,
  signal: "dont_know",
  status: "open",
  topic_key: "root_canal",
  topic_label: "Root canal treatment",
  kb_source_id: null,
  resolution: null,
  resolved_at: null,
  resolved_by: null,
};

const LEAD = {
  id: "lead-a",
  name: "Ramesh Kumar",
  phone_e164: "+919876543210",
  status: "new",
  source: "call",
  data: { name: "Ramesh Kumar" },
  schema_version: 1,
  call_count: 2,
  is_repeat_caller: false,
  last_call_id: "c1",
  created_at: "2026-08-10T06:00:00Z",
  updated_at: "2026-08-13T04:30:00Z",
  assigned_to: null,
  assigned_to_name: null,
};

const CAMPAIGN = {
  id: "0192f0aa-2222-7000-8000-000000000001",
  name: "Diwali offer",
  status: "draft",
  classification: "promotional",
  contacts: 120,
  connected: 0,
  created_at: "2026-08-12T09:00:00Z",
  launched_at: null,
  consent_provenance_blocker: null,
};

/**
 * `GET /v1/legal/readiness` with nothing accepted — the state the agreements screen has
 * the most markup in, and the state a client actually arrives in.
 */
const LEGAL_READINESS = {
  may_operate: false,
  verdict:
    "Your agreements have not been accepted, so this account cannot make outgoing calls or publish an agent yet.",
  outstanding_documents: 2,
  pending_legal_review: true,
  provisional_notice:
    "These documents are drafts and have not been through legal review.",
  acceptance_statement:
    "I accept the Terms of Service and the Privacy Policy on behalf of this business.",
  acceptance_statement_version: "1+pre-review",
  can_accept: true,
  can_accept_reason: null,
  documents: [
    {
      slug: "terms",
      title: "Terms of Service",
      href: "/legal/terms",
      blocking: true,
      version: "1+pre-review",
      provisional: true,
      effective_date: null,
      state: "never_accepted",
      headline: "Not accepted yet.",
      accepted_version: null,
      accepted_at: null,
      accepted_by_name: null,
    },
    {
      slug: "privacy",
      title: "Privacy Policy",
      href: "/legal/privacy",
      blocking: true,
      version: "1+pre-review",
      provisional: true,
      effective_date: null,
      state: "accepted",
      headline: "Accepted.",
      accepted_version: "1+pre-review",
      accepted_at: "2026-08-20T06:00:00Z",
      accepted_by_name: "Priya Nair",
    },
    {
      slug: "subprocessors",
      title: "Sub-processors",
      href: "/legal/subprocessors",
      blocking: false,
      version: "1+pre-review",
      provisional: true,
      effective_date: null,
      state: "not_required",
      headline: "Published for you to read. There is nothing to accept.",
      accepted_version: null,
      accepted_at: null,
      accepted_by_name: null,
    },
  ],
  blockers: [
    {
      rule: "agreements_not_accepted",
      title: "Agreements not accepted",
      reason: "This account has not accepted its agreements yet.",
      actor: "client",
      next_step:
        "The account owner reads each agreement and accepts it on this screen.",
    },
  ],
  // D-941 before its date: the "coming up" row and its link are on screen too.
  upcoming: [
    {
      rule: "a2p_declaration_missing",
      title: "Confirm your calling numbers before 17 Nov",
      reason: "From 17 Nov 2026, the law needs the numbers your agent calls from to be registered.",
      actor: "client",
      next_step: "Confirm your calling numbers on Verify your business.",
    },
  ],
};

/** The operations board of authorised numbers (D-941 amended): one filed, one to file. */
const CALLING_NUMBER_FILINGS = {
  enforced_from: "2026-11-17",
  alarm_from: "2026-11-10",
  alarm: true,
  clients: [
    {
      tenant_id: "t1",
      name: "Sri Clinic",
      slug: "sri-clinic",
      authorised_on: "2026-10-30",
      numbers: [
        { number: "+919848022338", filed_on: null, filing_reference: null },
        { number: "+914049001234", filed_on: "2026-11-02", filing_reference: "ACK-77" },
      ],
      unfiled: 1,
    },
  ],
};

/** The calling-number card in its fullest state: the form, open, before the date (D-941). */
const CALLING_NUMBERS_DUE = {
  recorded: false,
  state: null,
  notified_on: null,
  declared_clis: [],
  attested: false,
  attested_version: null,
  effective: false,
  rented_numbers: ["+919848022338", "+914049001234"],
  undeclared_clis: ["+919848022338"],
  applies: true,
  enforced_from: "2026-11-17",
  enforced: false,
  blocker: {
    rule: "a2p_declaration_missing",
    reason: "Confirm your calling numbers to place calls. Incoming calls still work.",
  },
  attestation_version: 2,
  attestation_text: "On behalf of this business I confirm the numbers listed.",
  attestation_sha256: "a".repeat(64),
};

const MEMBERS = [
  { id: "u1", name: "Priya Nair", role: "owner" },
  { id: "u2", name: "Kiran Babu", role: "staff" },
];

/** The Leads table's resolved columns (`apps/api/crm/columns.py`) — one fixed, one from
 *  the tenant's extraction schema, which is the shape the chooser and the CSV share. */
const LEAD_COLUMNS = [
  { key: "name", label: "Name", kind: "fixed", type: "text" },
  {
    key: "budget_band",
    label: "Budget band",
    kind: "extraction",
    type: "enum",
  },
];

const USAGE = {
  month: "2026-08",
  minutes_used: "120.5",
  calls: 41,
  included_minutes: 500,
  overage_minutes: "0",
  // BOTH SPELLINGS: the wire carries the deprecated pair beside the new one
  // for one release (hard rule 8 step 1, D-558), with identical figures.
  overage_minutes_base_rung: "0",
  overage_minutes_second_rung: "0",
  overage_minutes_premium: "0",
  overage_minutes_value: "0",
  overage_cost_inr: "0.00",
  overage_rate_inr: "6.5000",
  overage_rate_second_inr: null,
  overage_rate_value_inr: null,
  // D-455's model surcharge. Present and ZERO, which is the shipped state — every plan
  // quotes no surcharge until a founder sets one — and NOT absent: the field is required
  // on the wire, and a fixture missing it is a server this deployment cannot have.
  llm_surcharge_rate_inr: null,
  llm_surcharge_minutes: "0.00",
  llm_surcharge_inr: "0.00",
  llm_surcharge_tiers: [],
  monthly_fee_inr: "4999.00",
  cap_minutes: null,
  minutes_left: null,
  capped: false,
  spend_used_inr: "4999.00",
  // Required on the wire (D-536): every account answers it, trial or not.
  trial: { active: false, days_remaining: null, ends_at: null },
  trial_absorbed_inr: "0.00",
  plan_tier: "managed",
  credit_balance_inr: null,
};

/** A self-serve account that has just hit its AI ceiling — the state with the offer on
 *  it, so the sweep sees the notice, the button and the copy around them.
 *
 *  THE TWO COUNTS ARE PRODUCIBLE BY THE SERVER AT TODAY'S PRICE, and they were not: this
 *  fixture still carried 200 and 1,000, which divide ₹100 and ₹500 by a ₹0.50 nominal
 *  that has not existed since D-146. `billing/ai_quota.py` derives both from
 *  `assist_nominal_inr(model)` — ₹0.24 on `gpt-4o-mini` (D-410) — so ₹100 included is
 *  416 and the ₹500 block is 2,083. D-410 recomputed the same three figures in
 *  `aiQuota.test.tsx` and `callAssist.test.tsx` and did not reach this file; a fixture no
 *  server can answer with is a wrong number carrying a fixture's authority, and this one
 *  is the state an owner reads while deciding whether to spend ₹500.
 *
 *  `satisfies AiQuota` for the reason `wireFixtureGuard.test.ts` argues: the `Routes` map
 *  takes `unknown`, so a plain literal here is checked by nothing at all. It pins the
 *  SHAPE; the comment above is what pins the values, because no type can. */
const AI_QUOTA_AT_CEILING = {
  month: "2026-08",
  plan_tier: "self_serve",
  state: "ceiling_reached",
  included_inr: "100.00",
  used_inr: "100.00",
  allowance_inr: "100.00",
  remaining_inr: "0.00",
  requests_used: 214,
  requests_included: 416,
  requests_remaining: 0,
  kb_used_inr: "0.00",
  kb_requests_used: 0,
  balance_inr: "58.30",
  extra_purchased_inr: null,
  extra_block_inr: "500.00",
  extra_block_requests: 2083,
  extra_available: true,
  extra_unavailable_reason: null,
} satisfies AiQuota;

const FOLLOW_UP_SETTINGS: FollowUpSettings = {
  again: "never",
  max_days: 14,
  stop_on_reply: true,
  stop_on_won_lost: true,
};

const ANALYTICS_WINDOW = { days: 30, from_date: "2026-09-25", to_date: todayIST(), timezone: "Asia/Kolkata" as const };

/** The stats band with changes both ways and a figure with nothing to measure. */
const ANALYTICS_STATS = {
  window: ANALYTICS_WINDOW,
  previous_window: ANALYTICS_WINDOW,
  metrics: [
    { key: "calls", value: "29", previous: "17", change_pct: "70.6", higher_is_better: true },
    { key: "answered", value: "20", previous: "11", change_pct: "81.8", higher_is_better: true },
    { key: "answer_rate_pct", value: "69.0", previous: "64.7", change_pct: "6.6", higher_is_better: true },
    { key: "leads", value: "6", previous: "8", change_pct: "-25.0", higher_is_better: true },
    { key: "hot_leads", value: "2", previous: "0", change_pct: null, higher_is_better: true },
    { key: "avg_duration_s", value: null, previous: null, change_pct: null, higher_is_better: true },
    { key: "talk_minutes", value: "31.5", previous: "20.0", change_pct: "57.5", higher_is_better: true },
  ],
};

/** The performance screen's analytics reads for the default range, each with data to draw. */
function performanceAnalytics(): Routes {
  const q = `days=30&to=${todayIST()}&test_calls=false`;
  const cells = [];
  for (let weekday = 1; weekday <= 7; weekday += 1) {
    for (let hour = 0; hour < 24; hour += 1) cells.push({ weekday, hour, count: (weekday * hour) % 5 });
  }
  return {
    [`/v1/analytics/stats?${q}`]: ANALYTICS_STATS,
    [`/v1/analytics/heatmap?${q}&metric=calls`]: { metric: "calls", cells, max_count: 4, total: 300, window: ANALYTICS_WINDOW },
    [`/v1/analytics/durations?${q}&group_by=agent&bin_s=30`]: {
      group_by: "agent",
      bin_s: 30,
      bin_edges_s: Array.from({ length: 20 }, (_, i) => i * 30),
      groups: [
        { key: "a1", label: "Front desk", calls: 12, counts: Array.from({ length: 20 }, (_, i) => (i < 6 ? i : 0)).map((n) => n % 4), median_s: 95, p90_s: 151 },
        { key: "a2", label: "Recall", calls: 6, counts: Array.from({ length: 20 }, (_, i) => (i === 3 ? 6 : 0)), median_s: 105, p90_s: 110 },
      ],
      other_calls: 0,
      window: ANALYTICS_WINDOW,
    },
    [`/v1/analytics/summary?${q}&bucket=week`]: {
      window: ANALYTICS_WINDOW,
      bucket: "week",
      rows: [{ from_date: addDays(todayIST(), -6), to_date: todayIST(), calls: 12, answered: 9, leads: 3, spent_inr: "1240.50" }],
      calls: 12,
      answered: 9,
      leads: 3,
      spent_inr: "1240.50",
      spend_withheld: null,
    },
    [`/v1/analytics/call-groups?days=30&to=${todayIST()}&test_calls=false&by=caller&min_calls=2&limit=25`]: {
      window: ANALYTICS_WINDOW,
      by: "caller",
      calls: 12,
      groups_total: 1,
      repeat_groups: 1,
      min_calls: 2,
      groups: [
        { key: "l1", label: "Ravi Kumar", lead_id: "0192f0aa-0000-7000-8000-00000000000a", number_tail: "42", calls: 3, answered: 2, latest_at: "2026-10-26T09:30:00Z", latest_call_id: "0192f0aa-0000-7000-8000-0000000000c1", latest_status: "completed", latest_outcome: "answered", latest_business_outcome_label: null },
      ],
    },
    [`/v1/analytics/timeline?days=90&to=${todayIST()}&test_calls=false`]: {
      calls: 45,
      answered: 30,
      leads: 6,
      days: Array.from({ length: 90 }, (_, i) => ({ ist_date: addDays(todayIST(), i - 89), calls: i % 3, answered: i % 2, leads: 0 })),
      window: { ...ANALYTICS_WINDOW, days: 90 },
    },
  };
}

const DASHBOARD = {
  calls_today: 3,
  calls_7d: 24,
  leads_new_7d: 9,
  hot_leads_open: 2,
  calls_prev_7d: 0,
  calls_connected_7d: 19,
  calls_not_connected_7d: 4,
  leads_new_prev_7d: 0,
  avg_duration_s_7d: 118,
  sentiment_split: { positive: 12, neutral: 8, negative: 4 },
  outcome_split: { appointment_booked: 9, enquiry: 15 },
  after_hours_captured_7d: 4,
  after_hours_basis: "default_window",
  minutes_used_month: "120.5",
  daily_7d: [
    {
      ist_date: "2026-08-07",
      total: 4,
      completed: 3,
      no_answer: 1,
      failed: 0,
      in_flight: 0,
    },
    {
      ist_date: "2026-08-08",
      total: 6,
      completed: 4,
      no_answer: 1,
      failed: 1,
      in_flight: 0,
    },
  ],
};

const TENANT_SUMMARY = {
  id: "t1",
  name: "Sri Traders",
  slug: "sri-traders",
  status: "active",
  // Required on the wire; the redesigned roster prints it as a column (redesign #2).
  plan_tier: "prepaid",
  credit_inr: "3400.00",
  minutes_left: [
    { voice_tier: "clear", label: "Clear", minutes: 240 },
    { voice_tier: "studio", label: "Studio", minutes: 80 },
  ],
  vertical_template: "clinic",
  live_agents: 1,
  calls_7d: 12,
  leads: 4,
  last_call_at: null,
  holds: [],
  capped: false,
};

const HELD_TENANT = {
  tenant_id: "t1",
  name: "Sri Traders",
  slug: "sri-traders",
  plan_tier: "growth",
  signed_up_at: "2026-08-13T04:00:00Z",
  holds: ["kyc_missing"],
};

const PLATFORM = {
  load_shed_mode: "normal",
  outbound_halted: false,
  halt_reason: null,
  load_shed_reason: null,
  outbox_dead_letters: {
    depth: 9,
    oldest_at: "2026-08-04T04:15:00Z",
    by_job: [
      {
        job: "deliver_outbound_webhook",
        depth: 6,
        oldest_at: "2026-08-04T04:15:00Z",
      },
    ],
  },
  tm_registration: {
    status: "active",
    tm_id: "TM-110022",
    registered_at: "2026-01-04T06:30:00Z",
    verified_at: "2026-08-01T06:30:00Z",
    is_live: true,
  },
};

/**
 * The platform-configuration panel's read (PLATFORM-CONFIG §8 panel 2).
 *
 * Two fields rather than one, and not for volume: an EDITABLE row and an `env`-pinned
 * READ-ONLY row are different markup — one renders a button, the other renders the
 * refusal sentence with the variable name in it — so a one-row fixture would scan half
 * the panel.
 */
/** One installed credential and one that is not — different markup, so a one-row
 *  fixture would scan half the panel. Nothing here carries a value: there is no field
 *  on the wire that could. */
const OPS_SECRETS = {
  secrets: [
    {
      key: "cartesia_api_key",
      env_var: "CARTESIA_API_KEY",
      installed: true,
      version: 2,
      versions: 2,
      last_four: "9f3c",
      kek_id: 1633907231,
      created_at: "2026-08-10T06:30:00Z",
      created_by: "Ops",
      shadowed_by_env: false,
      testable: true,
    },
    {
      key: "sarvam_api_key",
      env_var: "SARVAM_API_KEY",
      installed: false,
      version: 0,
      versions: 0,
      last_four: "",
      kek_id: 0,
      created_at: null,
      created_by: null,
      shadowed_by_env: true,
      testable: true,
    },
  ],
};

const OPS_KEK = {
  active_kek_id: 1633907231,
  has_retired_kek: false,
  versions: 2,
  current: 2,
  pending: 0,
};

/**
 * `GET /v1/ops/fx-rate`, which `FxRatePanel` on the ops config screen reads.
 *
 * Its absence is why that screen's sweep was scanning a `ProblemNotice` instead of the
 * screen: the panel renders one on a failed query, and a route with no fixture fails.
 * `assertScreenRendered` is what turned that into a red test rather than a silent
 * vacuous pass — the whole reason it exists.
 *
 * `state: "live"` and `basis: "published"` on purpose. The stale and never-pulled
 * states render an extra warning, so scanning the LIVE state is the weaker choice and
 * would leave that warning unswept — but the panel's own stale/fallback rendering is
 * covered by its own suite, and this fixture's job is the screen around it.
 */
/**
 * The rate card in force — one thin rung and one healthy one, so the sweep sees the table,
 * the margin badges and the thin-margin warning box rather than only the empty state.
 */
const OPS_RATE_CARD = {
  effective_from: "2026-09-07T04:30:00Z",
  target_gross_margin_pct: "20",
  engine: "fake",
  cells: [
    {
      pack_id: "starter",
      amount_inr: "2000.00",
      voice_tier: "clear",
      tier_label: "Clear",
      inr_per_min: "5.0000",
      cost_floor_inr_per_min: "4.1211",
      gross_margin_pct: "17.60",
      below_target: true,
      below_floor: false,
      breakeven_call_minutes: null,
      cost_inr_per_min_at_volume: "4.1211",
      gross_margin_pct_at_volume: "17.60",
      below_target_at_volume: true,
      below_floor_at_volume: false,
    },
    {
      pack_id: "max",
      amount_inr: "50000.00",
      voice_tier: "studio",
      tier_label: "Studio",
      inr_per_min: "6.0000",
      cost_floor_inr_per_min: "5.5899",
      gross_margin_pct: "6.84",
      below_target: true,
      below_floor: false,
      breakeven_call_minutes: "126",
      cost_inr_per_min_at_volume: "4.9299",
      gross_margin_pct_at_volume: "17.84",
      below_target_at_volume: true,
      below_floor_at_volume: false,
    },
  ],
  // THE VOLUME BLOCK the panel refuses to render a cost column without (9 Sep 2026): a
  // Studio minute's cost is a function of the month's volume, so a fixture that omitted it
  // would exercise the refusal arm rather than the table.
  cartesia_volume: {
    month: "2026-09",
    measured_call_minutes: "200",
    measured_characters: "108000",
    month_days_elapsed: "30.00",
    month_days: 30,
    projected_call_minutes: "200",
    plan_bill_inr: "509.6800",
    plan_bill_attested: false,
    cost_inr_per_min: "4.9299",
    plan_id: "pro",
    modelled_chars_per_call_minute: "540",
    modelled_chars_basis: "assumed 540 chars/call-min (unmeasured - pilot gate 12)",
    fx_usd_inr: "88",
    fx_source: "frankfurter:FBIL",
    fx_as_of: "2026-09-08",
    floor_inr_per_min: "5.5899",
    best_marginal_cost_inr_per_min: "4.6395",
    refusal_floor_inr_per_min: "5.5899",
    refusal_floor_frozen: true,
    plan_crossover_call_minutes: "1439",
    plans: [
      {
        plan_id: "pro",
        fee_inr: "440",
        included_credits: "100000",
        included_call_minutes: "185",
        marginal_cost_inr_per_min: "5.5899",
        tts_concurrency: 3,
      },
    ],
    ladder: [
      { call_minutes: "200", plan_id: "pro", cost_inr_per_min: "4.9299" },
    ],
  },
};

const OPS_FX_RATE = {
  base_currency: "USD",
  quote_currency: "INR",
  effective_rate: "88.4200",
  manual_rate: "95.6600",
  manual_override: false,
  published_rate: "88.4200",
  published_source: "exchangerate.host",
  published_as_of: "2026-09-04",
  observed_at: "2026-09-04T06:00:00Z",
  last_checked_at: "2026-08-27T04:05:00Z",
  last_checked_label: "today",
  max_age_days: 7,
  state: "live",
  basis: "published",
  history: [],
};

const OPS_CONFIG = {
  fields: [
    {
      key: "self_serve_inr_per_min",
      label: "Self-serve price per minute (INR)",
      description: "The self-serve list price per calling minute.",
      section: "billing",
      subsection: "prices",
      nullable: false,
      engine_scope: null,
      used_by_current_engine: true,
      env_var: "SELF_SERVE_INR_PER_MIN",
      value: "6.00",
      source: "db",
      default: "6.00",
      has_default: true,
      kind: "decimal",
      options: [],
      control: SELF_SERVE_PRICE_META.control,
      editable: true,
      applies: "live",
      caveat: null,
      updated_by: "Ops",
      updated_at: "2026-08-12T09:00:00Z",
      note: "Q3 price change",
    },
    {
      key: "object_store_bucket",
      label: "Storage bucket",
      description: "The bucket the platform writes files to.",
      section: "infrastructure",
      subsection: "storage",
      nullable: false,
      engine_scope: null,
      used_by_current_engine: true,
      env_var: "OBJECT_STORE_BUCKET",
      value: "whyb-prod",
      source: "env",
      default: null,
      has_default: false,
      kind: "string",
      options: [],
      control: control("text"),
      editable: false,
      applies: "live",
      caveat: null,
      updated_by: null,
      updated_at: null,
      note: null,
    },
  ],
  sections: OPS_CONFIG_SECTIONS,
  config_version: 42,
  stale: false,
  never_loaded: false,
  config_changed_at: "2026-08-12T09:00:00Z",
  // THE ENV-ONLY SECTION, AND ITS ABSENCE WAS A REAL HOLE (D-614). This fixture is
  // untyped, so a missing key is invisible to `tsc` — and `bootstrap` was missing while
  // the screen happened not to read it. The day the panel did, the render threw inside
  // the a11y sweep. TWO rows, because the section has two shapes: a key that is set and one that is
  // not (a real fault, rendered as a warning).
  bootstrap: [
    {
      key: "app_env",
      label: "App env",
      env_var: "APP_ENV",
      reason: "it decides whether dev tokens are accepted.",
      configured: true,
    },
    {
      key: "resend_api_key",
      label: "Resend API key",
      env_var: "RESEND_API_KEY",
      reason: "the alert relay on the database host can only read this from the environment.",
      configured: false,
    },
  ],
};

// TWO rows whose states differ: an ATTESTED, offerable Azure model (its values, source and
// "offerable" badge render) and an OpenAI model that is NOT offerable and NOT attested (the
// greyed reference, the "needs a credential and a price" verdict and the "offered only once
// you attest" note render). A one-row fixture would leave half the panel's markup unscanned.
const OPS_MODEL_PRICES = {
  prices: [
    {
      model: "gpt-4o-mini",
      provider: "azure_openai",
      credential_installed: true,
      price_attested: true,
      offerable: true,
      input_usd_per_mtok: "0.150000",
      output_usd_per_mtok: "0.600000",
      cached_input_usd_per_mtok: null,
      effective_from: "2026-08-01T00:00:00Z",
      attested_at: "2026-08-12T09:00:00Z",
      attested_by: "Ops",
      source_note: "Azure invoice 2026-08",
      reference_input_usd_per_mtok: "0.15",
      reference_output_usd_per_mtok: "0.60",
      reference_verified: true,
    },
    {
      model: "gpt-5.6-luna",
      provider: "openai",
      credential_installed: false,
      price_attested: false,
      offerable: false,
      input_usd_per_mtok: null,
      output_usd_per_mtok: null,
      cached_input_usd_per_mtok: null,
      effective_from: null,
      attested_at: null,
      attested_by: null,
      source_note: null,
      reference_input_usd_per_mtok: "0.20",
      reference_output_usd_per_mtok: "1.20",
      reference_verified: false,
    },
  ],
  as_of: "2026-08-23T00:00:00Z",
  // THE VOICE LEG, on the same payload (D-547) and in its two states: a tier whose price an
  // operator has attested (the confirmed figure and its provenance render) and one that is
  // blocked until somebody types what their invoice says. A one-row fixture would leave
  // the blocked notice and the attestation form unscanned, which is the whole point of
  // this file.
  tts_prices: [
    {
      provider: "sarvam",
      tier_label: "Clear",
      tts_model: "bulbul:v3",
      credential_installed: true,
      price_attested: true,
      price_billable: true,
      offerable: true,
      billable_without_attestation_reason: null,
      reference_inr_per_1k_chars: "2.7000",
      inr_per_1k_chars: "2.7000",
      effective_from: "2026-09-20T00:00:00Z",
      attested_at: "2026-09-20T05:30:00Z",
      attested_by: "ops@whybvoice.com",
      source_note: "Sarvam pricing page, 8 Oct 2026",
    },
    {
      provider: "cartesia",
      tier_label: "Studio",
      tts_model: "sonic-3.5",
      credential_installed: true,
      price_attested: false,
      price_billable: false,
      offerable: false,
      billable_without_attestation_reason: null,
      reference_inr_per_1k_chars: "3.4496",
      inr_per_1k_chars: null,
      effective_from: null,
      attested_at: null,
      attested_by: null,
      source_note: null,
    },
  ],
  // THE ENCODER LEG, on the same payload (D-608) and in its two states: one still waiting
  // for a price (the "indexed by word-matching only" notice and the attestation form
  // render) and one already priced (the confirmed-figure grid and the provenance rows
  // render). A one-row fixture would leave half the section's markup unscanned, which is
  // the whole point of this file.
  embedding_prices: [
    {
      model: "test-embedding-unpriced",
      provider: "azure_openai",
      used_for: "a second, test-only encoder still waiting for a price",
      dimensions: 1536,
      credential_installed: true,
      price_attested: false,
      usable: false,
      input_usd_per_mtok: null,
      effective_from: null,
      attested_at: null,
      attested_by: null,
      source_note: null,
      reference_input_usd_per_mtok: "0.02",
      reference_verified: false,
    },
    {
      model: "text-embedding-3-small",
      provider: "azure_openai",
      used_for: "semantic search over a client's own knowledge, their past calls and their leads",
      dimensions: 1536,
      credential_installed: true,
      price_attested: true,
      usable: true,
      input_usd_per_mtok: "0.020000",
      effective_from: "2026-08-01T00:00:00Z",
      attested_at: "2026-08-01T00:00:00Z",
      attested_by: "Ops",
      source_note: "Azure invoice 2026-07, embeddings line",
      reference_input_usd_per_mtok: "0.02",
      reference_verified: false,
    },
  ],
};

// TWO legs whose states differ: an ATTESTED, eligible Azure leg (its facts grid, provenance
// and the "assistant may run here" notice render) and a Google leg that is NOT eligible and
// NOT attested (the blocked-reason notice, the "nobody has looked" note and the record form
// render). A one-leg fixture would leave half the panel's markup unscanned.
const OPS_DASHBOARD_DATA_USE = {
  providers: [
    {
      provider: "azure_openai",
      eligible: true,
      blocked_reason: null,
      dashboard_leg_built: true,
      vendor_account_ref: "whyb-eastus2",
      paid_tier_confirmed: true,
      no_training_opt_in_confirmed: true,
      attested_at: "2026-08-20T09:00:00Z",
      attested_by: "Ops",
      source_note: "Azure portal read 2026-08-20",
    },
    {
      provider: "google",
      eligible: false,
      blocked_reason:
        "This platform cannot yet build a dashboard chat request for Google.",
      dashboard_leg_built: false,
      vendor_account_ref: null,
      paid_tier_confirmed: null,
      no_training_opt_in_confirmed: null,
      attested_at: null,
      attested_by: null,
      source_note: null,
    },
  ],
  statement:
    "I have opened this provider's own console and checked the account our API key belongs to.",
};

// The in-call attestation (D-839): Google not yet attested, so the "nobody has looked" note
// and the record button render.
const OPS_IN_CALL_DATA_USE = {
  providers: [
    {
      provider: "google",
      permits: false,
      vendor_account_ref: null,
      paid_tier_confirmed: null,
      no_training_opt_in_confirmed: null,
      attested_at: null,
      attested_by: null,
      source_note: null,
    },
  ],
  statement: "I have opened this provider's own console and checked the account our API key belongs to.",
};

/**
 * The identity record, shared by the client screen that submits it and the admin screen
 * that decides it — they read the SAME endpoint (`/v1/compliance/kyc`), the admin one
 * through a view-as session, which is why one fixture serves both.
 */
const KYC_RECORD = {
  recorded: true,
  status: "submitted",
  is_verified: false,
  number_purchase_available: false,
  rejection_reason: null,
  document_kind: "gstin",
  document_ref: "29ABCDE1234F1Z5",
  entity_type: "private_limited",
  evidence_ref: "dpdp/kyc/2026/0007",
  signatory_name: "A Reddy",
  submitted_at: "2026-02-01T06:00:00Z",
  verified_at: null,
};

/** The same record with D-692's fields, for the screens that read them. */
const KYC_RECORD_D692 = {
  ...KYC_RECORD,
  status: "not_started",
  self_verification_available: true,
  kyc_path: null,
  legal_business_name: "Sri Clinic Pvt Ltd",
  gst_registered: true,
  gstin: "36AABCT1234C1Z5",
  owner_id_type: null,
  owner_id_masked: null,
  name_match: null,
  digilocker_required: false,
  digilocker_required_reason: null,
  digilocker_outstanding: false,
  documents: [
    {
      id: "doc-1",
      slot: "business",
      kind: "gst",
      filename: "gst.pdf",
      content_type: "application/pdf",
      size_bytes: 1200,
      uploaded_at: "2026-02-01T06:00:00Z",
      held: true,
    },
  ],
};

const ADMIN_KYC = {
  ...KYC_RECORD_D692,
  tenant_id: "t1",
  status: "submitted",
  kyc_path: "manual",
  owner_name: "A Reddy",
  owner_id_type: "pan",
  owner_id_masked: "XXXXX1234X",
  owner_pan_checked: false,
  owner_pan_checked_at: null,
  owner_pan_checked_by: null,
  verified_name: null,
  verification_provider: null,
  verification_reference: null,
  digilocker_required_at: null,
  digilocker_verified_at: null,
  pledge_accepted_version: null,
  pledge_accepted_at: null,
  pledge_current_version: 1,
};

const PLEDGE = {
  version: 1,
  pledge_text: "No cold calls.",
  text_sha256: "0".repeat(64),
  accepted_version: null,
  accepted_at: null,
  is_current: false,
};

/** The admin tenant screens all hang off one tenant read plus the panels around it. */
/** One dated agreement, populated so the commercials screen renders every panel. */
const PLAN_ROW = {
  id: "plan-1",
  setup_fee_inr: "5000.0000",
  monthly_fee_inr: "9999.0000",
  included_minutes: 500,
  overage_rate_inr: "7.1250",
  overage_rate_second_inr: null,
  overage_rate_value_inr: null,
  hard_cap_minutes: 2000,
  hard_cap_spend_inr: "20000.0000",
  client_cap_minutes: null,
  client_cap_spend_inr: null,
  concurrency_ceiling: 10,
  effective_from: null,
  effective_to: null,
  created_at: "2026-08-01T04:00:00Z",
  states_pricing: true,
};

/** A client whose closure is filed and whose grace window is still running. */
const CLOSED_ACCOUNT = {
  tenant_id: "t1",
  status: "churned",
  closed_at: "2026-08-20T05:30:00Z",
  erase_after: "2026-09-19T05:30:00Z",
  reason: "The clinic has closed its second branch and is not renewing.",
  closed_by: "0192f0aa-7777-7000-8000-0000000000d2",
  erased_at: null,
  restorable: true,
  days_remaining: 13,
  forfeited_credit_inr: "0.00",
};

/** The business record the correction form reads back. */
const TENANT_PROFILE = {
  tenant_id: "t1",
  name: "Sri Clinic",
  slug: "acme",
  status: "active",
  billing_email: "accounts@sriclinic.example",
  vertical_template: "clinic",
  verticals: ["clinic", "real_estate", "insurance", "education", "custom"],
};

/** Two live keys: one just cut, one that has been re-sent four times. */
const PENDING_INVITATIONS = [
  {
    id: "0192f0aa-8888-7000-8000-000000000001",
    email: "owner@sriclinic.example",
    role: "owner",
    invited_at: "2026-09-05T05:30:00Z",
    expires_at: "2026-09-08T05:30:00Z",
    last_sent_at: "2026-09-05T05:30:00Z",
    send_count: 1,
  },
  {
    id: "0192f0aa-8888-7000-8000-000000000002",
    email: "reception@sriclinic.example",
    role: "staff",
    invited_at: "2026-09-01T05:30:00Z",
    expires_at: "2026-09-07T05:30:00Z",
    last_sent_at: "2026-09-04T09:15:00Z",
    send_count: 4,
  },
];

const TENANT_ROUTES: Routes = {
  "/v1/admin/me": ADMIN_ME,
  // The overview's health summary (redesign #2), healthy, so its sections are all swept.
  ...adminOverviewSummaryReads("t1"),
  // Nobody invited yet, so the "No owner invited yet" notice and its invite form are swept.
  "/v1/admin/tenants/t1/owner-status": { owner_present: false, invite_pending: false },
  // An account given a business type by default, so the prompt is scanned too (D-722).
  "/v1/admin/tenants/t1/business-type": {
    tenant_id: "t1",
    business_type: null,
    business_type_label: null,
    unconfirmed: {
      given: "clinic",
      given_label: "Clinic or health",
      suggested: "retail",
      suggested_label: "Shop, food or produce",
      reason: "sells chilli powder",
      suggested_at: "2026-10-11T06:00:00Z",
    },
    choices: [{ value: "retail", label: "Shop, food or produce" }],
  },
  // The KYC screen reads this through `viewAsSession(tenant.slug)`, so the request only
  // goes out AFTER the tenant read lands. Absent from this table the screen rendered its
  // generic failure notice instead of the record — and did so late enough that the scan
  // sometimes finished first, which is the vacuous pass `assertScreenRendered` exists to
  // refuse. It surfaced as an order-dependent failure the moment this file grew screens
  // ahead of it; the hole was always there.
  "/v1/compliance/kyc": KYC_RECORD,
  "/v1/admin/tenants/t1": TENANT_SUMMARY,
  "/v1/admin/tenants/t1/margin": {
    month: "2026-08",
    minutes_used: "1204.5",
    calls: 412,
    revenue_inr: "1015900.00",
    rental_revenue_inr: "0.00",
    cost_inr: "402350.50",
    margin_inr: "613549.50",
    margin_pct: "60.39",
    legs_unpriced: 0,
    trial_cost_inr: "0.00",
    trial_in_month: false,
    paid_cost_inr: "402350.50",
    paid_margin_inr: "613549.50",
    paid_margin_pct: "60.39",
    tiers: {
      // BOTH SPELLINGS, because that is what the wire carries for one release
      // (hard rule 8 step 1, D-558): `*_base_rung` / `*_second_rung` are the
      // names, `*_premium` / `*_value` are deprecated and carry the identical
      // figure. The screen prefers the new pair;
      // `rungRenameFallback.test.tsx` is the one that omits it.
      minutes_base_rung: "900.00",
      minutes_second_rung: "280.00",
      minutes_premium: "900.00",
      minutes_value: "280.00",
      minutes_unattributed: "24.50",
      cost_base_rung_inr: "300000.00",
      cost_second_rung_inr: "90000.00",
      cost_premium_inr: "300000.00",
      cost_value_inr: "90000.00",
      cost_unattributed_inr: "12350.50",
    },
  } satisfies Margin,
  "/v1/kb/sources?status=pending_approval": [],
  "/v1/kb/sources?status=approved": [],
  "/v1/agents": [AGENT],
  "/v1/campaigns/numbers": [],
  "/v1/campaigns/templates": [],
  // The new and edit campaign pages offer the agent's own outcomes as goals.
  "/v1/call-outcomes": { max_outcomes: 8, agents: [] },
  // The owner's WhatsApp alert state, read by the operator panel. GRANTED on purpose:
  // it renders the "recorded on" line and the withdrawal control, which the never-asked
  // state does not.
  "/v1/admin/tenants/t1/whatsapp-alerts": {
    status: "granted",
    channel: "self_serve_console",
    captured_at: "2026-08-12T09:00:00Z",
    notice_version: "whatsapp-alerts-v1",
    messageable: true,
    current_notice_version: "whatsapp-alerts-v1",
    current_notice_text:
      "I agree that WHYB Voice may send WhatsApp messages to this number to alert me about activity in my own account, such as a hot lead.",
    delivery_available: false,
    delivery_unavailable_reason: "no_credential",
  },
  "/v1/billing/caps": {
    month: "2026-08",
    plan_cap_minutes: 5000,
    plan_cap_spend_inr: "40000.00",
    client_cap_minutes: null,
    client_cap_spend_inr: null,
    effective_cap_minutes: 5000,
    effective_cap_spend_inr: "40000.00",
    minutes_used: "812.00",
    spend_used_inr: "5002.40",
    capped: false,
    trial_active: false,
  },
};

/** A stored QA report, exactly as `GET /v1/quality/reports` serves one (D-15). */
const QA_REPORT = {
  version: 1,
  client: "acme",
  vertical: "clinic",
  as_of: "2026-07-31",
  model: "offline-heuristic",
  scenarios_total: 58,
  defects: 0,
  red_team: 11,
  everything_captured: { passed: 44, total: 58, basis: "measured" },
  field_left_blank: { passed: 14, total: 58, basis: "measured" },
  trend: "no_baseline",
  scenario_classes: [
    {
      scenario: 1,
      label: "A normal call, start to finish",
      meaning: "the caller's details reach your leads list correctly",
      count: 13,
    },
  ],
  known_limits: [{ label: "Budget (lakhs)", scenarios: 4 }],
};

/**
 * `GET /v1/admin/tenants/{id}/feature-flags` (SURFACES §1), populated so both shapes of
 * row render: a declared flag this client is explicitly overridden on, and a stored row
 * for a flag this build no longer declares.
 */
const FEATURE_FLAGS = {
  tenant_id: "t1",
  items: [
    {
      flag: "call_timing_breakdown",
      declared: true,
      description:
        "Show the per-call timing breakdown on this client's call detail screen. A debug view.",
      consumed_by: null,
      platform_default: false,
      override: true,
      enabled: true,
      source: "tenant_override",
      reason: "Latency complaint on ticket 4471 — timings on for the week.",
      set_by_admin_id: "admin-1",
      set_at: "2026-08-13T04:30:00Z",
    },
    {
      flag: "retired_beta_view",
      declared: false,
      description: null,
      consumed_by: null,
      platform_default: null,
      override: true,
      enabled: false,
      source: "tenant_override",
      reason: "Left over from an older release.",
      set_by_admin_id: "admin-1",
      set_at: "2026-06-01T04:30:00Z",
    },
  ],
};

/**
 * `GET /v1/admin/organizations/{org_id}/llm-defaults`, populated so every shape on the
 * model screen renders: a client with a default OF THEIR OWN (so the "in effect / from
 * this client's own choice" row and the price comparisons appear), a platform default to
 * fall back to, and a second priced option to compare it against.
 */
const LLM_DEFAULTS = {
  default_llm_model: "gpt-4.1-mini",
  chosen_on: "account",
  effective_default: "gpt-4.1-mini",
  available: [
    {
      model: "gpt-4o-mini",
      provider: "azure-openai",
      platform_cost_inr_per_minute: "0.2400",
      client_surcharge_inr_per_minute: "0",
      is_platform_default: true,
    },
    {
      model: "gpt-4.1-mini",
      provider: "azure-openai",
      platform_cost_inr_per_minute: "0.4830",
      client_surcharge_inr_per_minute: "1.5000",
      is_platform_default: false,
    },
  ],
  // Each agent's real model, which the admin Agents screen reads (D-680).
  agents: [],
};

/** One row of the weekly QA spot-check queue (SURFACES §1). */
const QA_SAMPLE = {
  id: "s1",
  tenant_id: "t1",
  tenant_name: "Sri Traders",
  tenant_slug: "sri-traders",
  call_id: "c1",
  agent_name: "Reception",
  week_start: "2026-08-03",
  population: 40,
  target: 2,
  selection_rank: 1,
  selection_seed: "t1:2026-08-03",
  selected_at: "2026-08-10T04:00:00Z",
  started_at: "2026-08-05T06:30:00Z",
  duration_s: 154,
  direction: "inbound",
  outcome_tag: "answered",
  sentiment: "positive",
  disclosure_played: true,
  verdict: null,
  reviewed_at: null,
};

/** One held line with callers to ring back, the state with the most markup on it. */
const LINE_INCIDENTS = {
  open: 1,
  items: [
    {
      id: "019f1000-0000-7000-8000-000000000001",
      agent_id: "019f1000-0000-7000-8000-0000000000a1",
      agent_name: "Reception",
      kind: "line_protected",
      protection: "paused",
      state: "open",
      opened_at: "2026-10-09T04:00:00Z",
      resolved_at: null,
      campaigns_paused: 1,
      requeued: 0,
      missed_calls: 0,
      must_act: false,
      can_restore: true,
      headline: "“Reception” is not taking calls properly",
      what_happened: "Most recent calls to “Reception” were cut off or went silent.",
      what_we_did:
        "We stopped it answering, so callers hear a short message asking them to try again later. 1 campaign using it is paused.",
      your_part: "Nothing right now. We will tell you as soon as the line is back.",
      call_backs: [{ call_id: "019f1000-0000-7000-8000-0000000000c1", at: "2026-10-09T04:05:00Z" }],
    },
  ],
};

const HEALER_PROPOSALS = {
  pending: 1,
  items: [
    {
      id: "019f1000-0000-7000-8000-0000000000p1",
      agent_id: "019f1000-0000-7000-8000-0000000000a1",
      agent_name: "Reception",
      kind: "rollback_prompt",
      status: "pending",
      title: "Go back to the previous script",
      body: "Calls started going worse soon after the script was last changed.",
      action_label: "Restore previous script",
      screen: null,
      can_apply: true,
      created_at: "2026-10-09T04:10:00Z",
      decided_at: null,
    },
  ],
};

/** A live inbound line (D-997) in the front desk's voice. */
const INBOUND_LINE: InboundLine = {
  id: "line-1",
  name: "Calls to your number",
  call_languages: ["te-IN"],
  example_limits: { turns_min: 3, turns_max: 5, line_max: 200 },
  agent_id: AGENT.id,
  agent_name: AGENT.name,
  main_task: "Answer questions about our services and book a visit.",
  script: { ...EMPTY_SCRIPT, opening_line: "Namaskaram, Sri Clinic.", goal: "Book a visit." },
  proposal: null,
  version: 1,
  published_at: "2026-11-16T04:00:00Z",
  live: true,
  awaits_put_live: false,
  actions_off: [],
  source_ids: ["note-1"],
  numbers: [{ id: "num-1", e164: "+918041234567" }],
  created_at: "2026-11-16T03:00:00Z",
};

const CLIENT_SCREENS: Screen[] = [
  {
    // D-746: Phone numbers on "Your existing number": a working line with both findings,
    // quiet for three days, the codes open on Airtel and one settled test.
    file: "c/[slug]/phone-number/page.tsx",
    search: "section=existing",
    realm: "client",
    element: () => <PhoneNumberPage />,
    routes: {
      "/v1/me": ME,
      "/v1/forwarding": WITH_LINE,
      "/v1/forwarding/codes": CODES,
      "/v1/forwarding/lines/l1/tests?limit=5": [SETTLED_TEST],
    },
  },
  {
    // D-746: the onboarding guide's first step (a WHYB Voice number, no existing number).
    file: "c/[slug]/phone-number/existing-number/page.tsx",
    realm: "client",
    element: () => <ExistingNumberPage />,
    routes: {
      "/v1/me": ME,
      "/v1/forwarding": READY_TO_FORWARD,
    },
  },
  {
    // A held line with a caller to ring back, a saved backup phone and a pending script
    // rollback: every part of the screen renders.
    file: "c/[slug]/settings/line-protection/page.tsx",
    realm: "client",
    element: () => <LineProtectionPage />,
    routes: {
      "/v1/me": ME,
      "/v1/healer/incidents?days=30&limit=20": LINE_INCIDENTS,
      "/v1/healer/fallback-phone": {
        phone_e164: "+919000000071",
        updated_at: "2026-10-09T03:00:00Z",
        forwarding_supported: true,
        forwarding_best_effort: false,
      },
      "/v1/healer/proposals?days=30&limit=20": HEALER_PROPOSALS,
    },
  },
  {
    // Both account notice switches off, with the recording warning on screen (D-1021).
    file: "c/[slug]/settings/call-notices/page.tsx",
    realm: "client",
    element: () => <CallNoticesPage />,
    routes: {
      "/v1/me": ME,
      "/v1/organization/call-notices": {
        ai_disclosure_enabled: false,
        recording_notice_enabled: false,
        calls_recorded: true,
        truthful_answer_rule: "The agent never claims to be human. Ask it and it says so.",
      },
    },
  },
  {
    // One component degraded and one posted problem, so both lists render.
    file: "status/page.tsx",
    realm: "client",
    element: () => <StatusPage />,
    routes: {
      "/v1/public/status": {
        components: [
          { key: "calls", name: "Phone calls", state: "degraded" },
          { key: "numbers", name: "Phone numbers", state: "operational" },
          { key: "dashboard", name: "Dashboard", state: "operational" },
          { key: "assistant", name: "Assistant", state: "operational" },
        ],
        incidents: [
          {
            id: "019f1000-0000-7000-8000-0000000000s1",
            title: "Calls are not connecting for some customers",
            component: "calls",
            state: "ongoing",
            started_at: "2026-10-09T04:00:00Z",
            resolved_at: null,
          },
        ],
        updated_at: "2026-10-09T04:20:00Z",
      },
    },
  },
  {
    // The client shell: sidebar, nav and the mobile drawer that every screen renders
    // inside. `children` stands in for the page so the scan is about the CHROME.
    file: "c/[slug]/layout.tsx",
    realm: "client",
    element: () => (
      <ClientRealmLayout params={slug}>
        <p>screen body</p>
      </ClientRealmLayout>
    ),
    routes: {
      "/v1/maintenance": NO_MAINTENANCE,
      // Not ready to operate, so the sweep covers the readiness banner rather than its absence.
      "/v1/legal/readiness": LEGAL_READINESS,
      "/v1/me": ME,
      "/v1/attention": { total: 1, counts: { lead_blocked: 1 }, items: [] },
      // One call in progress, so the sweep covers the header's live-calls pill.
      [LIVE_CALLS_PATH]: [{ ...CALL, id: "live-1", status: "in_progress" }],
      // What it costs a minute, so the pill's money words are swept (W9.3).
      "/v1/billing/wallet/live-rate": { calls: 1, inr_per_min: "6.00" },
      // On the last day of a trial, so the sweep covers the trial strip in its fullest
      // state: the warning tone and the Add credit link.
      "/v1/billing/wallet": prepaidWallet({ trial: activeTrialBlock({ days_remaining: 1 }) }),
      // An announcement with a link, so the strip and its dismiss button are swept.
      "/v1/announcements": {
        items: [
          {
            id: "ann-1",
            message: "Calls may be slow tonight from 11pm",
            tone: "warning",
            link_url: "/billing",
            link_label: "Check your credit",
            starts_at: "2026-10-24T00:00:00Z",
            ends_at: null,
          },
        ],
      },
      [NOTIFICATIONS_PATH]: {
        items: [
          {
            id: "lead-1",
            source: "attention",
            kind: "lead_hot",
            title: "Ravi is interested",
            detail: "Asked for a call back",
            href: "/leads/lead-1",
            link_label: null,
            occurred_at: "2026-10-24T05:00:00Z",
            tone: "info",
            unread: true,
          },
        ],
        unread: 1,
        attention_total: 1,
        seen_through: null,
      },
    },
  },
  {
    file: "c/[slug]/page.tsx",
    realm: "client",
    element: () => <DashboardPage params={slug} />,
    routes: {
      // D-944: the daily summary offered (off) and the cost per lead, both swept.
      [DAILY_SUMMARY_PATH]: { enabled: false, email_addresses: 1, whatsapp: false },
      [COST_PER_RESULT_ROUTE]: COST_PER_RESULT,
      // A WHYB Voice number and no existing number yet, so the forwarding prompt is swept.
      "/v1/forwarding": READY_TO_FORWARD,
      // Setup not finished, so the setup step in the dashboard's next steps is swept.
      "/v1/business-profile": businessProfileFixture({
        setup: {
          steps: [
            { id: "hours", state: "done" },
            { id: "branches", state: "skipped" },
            { id: "services", state: "todo" },
            { id: "faqs", state: "todo" },
            { id: "staff", state: "todo" },
            { id: "booking", state: "todo" },
            { id: "contacts", state: "todo" },
            { id: "languages", state: "todo" },
          ],
          started: true,
          dismissed: false,
          complete: false,
          on_dashboard: true,
          nudges: [],
        },
        blockers: [{ code: "branch_missing", step: "branches", message: "Add your address." }],
      }),
      "/v1/attention": { total: 1, counts: { lead_blocked: 1 }, items: [] },
      "/v1/healer/incidents?days=30&limit=20": LINE_INCIDENTS,
      "/v1/me": ME,
      "/v1/dashboard": DASHBOARD,
      // A paid account part-way through going live, so the invite card is swept (D-859).
      "/v1/go-live": {
        due: false,
        owed_at: "2026-10-23T06:00:00Z",
        finished_at: null,
        dismissed_at: "2026-10-23T07:00:00Z",
        current: "verify",
        verify: "todo",
        agreements: "done",
        pledge: "todo",
        number: "locked",
        numbers: 0,
        switch_on: "todo",
        live_agents: 0,
      },
      "/v1/usage": USAGE,
      // The calling-credit tile, in the state worth sweeping: STOPPED, which is the one
      // that carries a sentence and a link rather than a figure alone.
      "/v1/billing/wallet": WALLET_STOPPED,
      "/v1/calls?limit=6": [CALL],
      "/v1/calls?status=in_progress&limit=20": [CALL],
      // "Your agents" and "This week" read the roster and its activity.
      "/v1/campaigns": [],
      // A held number (D-860), so its notice above the figures is swept.
      "/v1/campaigns/numbers": [
        {
          id: "number-held",
          e164: "+918012345671",
          series: "standard",
          dlt_status: "pending",
          supplied_by_us: true,
          answerable: false,
          agent_id: "agent-1",
          direction: "both",
          held: true,
          release_at: "2026-11-06T18:30:00Z",
        },
      ],
      "/v1/agents": [AGENT],
      "/v1/agents/stats": [{ agent_id: "agent-1", status: "live", calls_total: 12, calls_connected: 9, calls_inbound: 0, calls_outbound: 12, last_call_at: "2026-08-13T05:00:00Z", outcomes: { resolved: 6, needs_follow_up: 2, transferred: 0, dropped: 1 } }],
      // One OPEN gap, so the sweep covers the "questions your agents could not answer" row
      // and its link in "Next steps". The full gap card is swept on the agent page.
      "/v1/knowledge-gaps?status=open&limit=20": {
        items: [KNOWLEDGE_GAP],
        open_count: 1,
        total: 1,
      },
      // Figures with changes both ways, and a readiness score with fixes to make.
      "/v1/analytics/stats?test_calls=false": ANALYTICS_STATS,
      "/v1/readiness": {
        score: 62,
        // One scored agent, so the readiness meter and its ⓘ in "Next steps" are swept too.
        agents: [{ agent_id: "agent-1", agent_name: "Reception", score: 62, components: [], fixes: [] }],
        top_fixes: [
          { component: "job", action: "Give it a job: an Inbound line or a campaign.", href: "/inbound", points: 20 },
          { component: "knowledge", action: "Add what your business does to Knowledge.", href: "/knowledge", points: 10 },
        ],
        computed_at: "2026-10-24T05:00:00Z",
      },
    },
  },
  {
    // Two reports so the month picker renders — a single-report fixture would leave the
    // chip group unscanned, which is the control on this screen most likely to be wrong.
    file: "c/[slug]/quality/page.tsx",
    realm: "client",
    element: () => <QualityPage />,
    routes: {
      "/v1/me": ME,
      "/v1/quality/reports": [
        QA_REPORT,
        { ...QA_REPORT, as_of: "2026-06-30", defects: 1 },
      ],
    },
  },
  {
    file: "c/[slug]/calls/page.tsx",
    realm: "client",
    element: () => <CallsPage params={slug} />,
    routes: {
      "/v1/me": ME,
      "/v1/calls?limit=100": [CALL],
      "/v1/agents": [AGENT],
      "/v1/calls/views": { items: [] }, "/v1/campaigns": [], "/v1/inbound-lines": { lines: [] },
    },
  },
  {
    file: "c/[slug]/calls/[callId]/page.tsx",
    realm: "client",
    element: () => (
      <CallDetailPage
        params={Promise.resolve({ slug: "acme", callId: "c1" })}
      />
    ),
    routes: {
      "/v1/me": ME,
      "/v1/agents": [AGENT],
      // The REAL field names. This fixture used to send `turns` / `role` / `at_ms` /
      // `recording_available` — none of which the API has — so the page rendered an
      // empty transcript and no recording control, and axe was scanning a screen with
      // most of its content missing. The compiler could not catch it because a `Routes`
      // value is `unknown`; `satisfies CallDetail` is what makes it catchable now.
      "/v1/calls/c1": {
        ...CALL,
        transcript: [
          {
            idx: 0,
            speaker: "agent",
            start_approximate: false, likely_cut_off: false,
            text: "Namaskaram, Sri Clinic.",
            start_ms: 0,
            redacted: true,
          },
          {
            idx: 1,
            speaker: "caller",
            start_approximate: false, likely_cut_off: false,
            text: "I need a Tuesday slot.",
            start_ms: 2400,
            redacted: true,
          },
        ],
        has_recording: true,
        disclosure_played: true,
        extraction: { name: "Ramesh Kumar" },
        captured: [
          { key: "name", label: "Name", type: "text", core: true, current: true, source: "call", value: "Ramesh Kumar" },
        ],
        extraction_valid: true,
        unclear_fields: [],
        interest_moments_label: "Buying signal",
        next_step_by: null,
        goal: null,
        moments: [
          {
            at_ms: 2400,
            turn_idx: 0,
            kind: "field_captured",
            category: "details",
            label: "Name captured",
            source: "derived",
            precision: "approximate",
            importance: 2,
          },
          {
            at_ms: 9000,
            turn_idx: 1,
            kind: "asked_delivery_or_payment",
            category: "buying",
            label: "Caller asked about payment",
            source: "model",
            precision: "approximate",
            importance: 2,
          },
        ],
        // On a turn that is on screen, so the card and its jump button are swept.
        mistakes: [
          { kind: "brackets", label: "Read out something in brackets", instead: "Say each name once.", turn_idx: 0, fix: "in_script" },
          { kind: "said_again", label: "Said the same line again", instead: "Ask once in other words.", turn_idx: 0, fix: "told" },
          { kind: "too_long", label: "Said too much in one turn", instead: "Say one or two short sentences.", turn_idx: 0, fix: "told" },
        ],
        mistakes_shown: 2,
        mistakes_script: { kind: "campaign", id: "camp-1", name: "App set-up" },
        // "Where the call got to", a done step jumping to a turn on screen, so it is swept too.
        steps: [
          { step: 1, name: "Remembers the app", state: "reached", turn_idx: 0 },
          { step: 2, name: "Installs it", state: "not_reached", turn_idx: null },
          { step: 3, name: "Logs in", state: "unclear", turn_idx: null },
        ],
        summary_state: "ready",
        test_call: false,
        caller_id_hidden: false,
        forwarding_test: false,
        forwarded_to_phone: false,
        not_placed_reason: null,
        translation_state: "not_needed",
        language: "te-IN",
        quality: null,
        signals: [],
        timeline: null,
        insights: null,
      } satisfies CallDetail,
      "/v1/calls/c1/callback": { eligible: false, reason: "consent_missing" },
    },
  },
  {
    file: "c/[slug]/leads/page.tsx",
    realm: "client",
    element: () => <LeadsPage />,
    routes: {
      "/v1/me": ME,
      "/v1/agents": [AGENT],
      "/v1/members": MEMBERS,
      "POST /v1/leads/search": {
        items: [LEAD],
        // The server's resolved column list (`crm.columns`), one fixed column and one
        // extraction column, so the sweep sees the table the chooser actually renders.
        columns: LEAD_COLUMNS,
        available_columns: LEAD_COLUMNS,
        dropped_column_keys: [],
        total: 1,
        limit: 100,
        offset: 0,
        status_counts_matching_search: {
          new: 1,
          contacted: 0,
          interested: 0,
          hot: 0,
          won: 0,
          lost: 0,
        },
      },
      // The facet rail is part of this screen now, and it is swept WITH values in it —
      // an empty rail renders nothing and would prove nothing about its labelling.
      "/v1/leads/facets": {
        facets: [
          {
            key: "budget_band",
            label: "Budget band",
            values: [
              { value: "over_50l", count: 3, declared: true },
              { value: "under_20l", count: 1, declared: true },
            ],
          },
        ],
        omitted_field_count: 0,
      },
      "/v1/leads/views": {
        items: [
          {
            id: "view-1",
            name: "Hot this week",
            filters: {
              status: "hot",
              agent_id: null,
              assigned_to_me: false,
              fields: {},
            },
            columns: null,
            stale_filter_keys: [],
            stale_column_keys: [],
            created_at: "2026-08-10T06:00:00Z",
            updated_at: "2026-08-10T06:00:00Z",
          },
        ],
      },
      "/v1/lead-fields": LEAD_FIELDS_CORE_ONLY,
    },
  },
  {
    file: "c/[slug]/leads/[leadId]/page.tsx",
    realm: "client",
    element: () => (
      <LeadDetailPage
        params={Promise.resolve({ slug: "acme", leadId: "lead-a" })}
      />
    ),
    routes: {
      "/v1/me": ME,
      "/v1/agents": [AGENT],
      "/v1/members": MEMBERS,
      "/v1/leads/lead-a": { ...LEAD, columns: LEAD_COLUMNS },
      "/v1/leads/lead-a/timeline?limit=50": {
        items: [
          {
            kind: "call",
            id: "c1",
            at: "2026-08-13T04:30:00Z",
            title: "Inbound call",
            detail: "Caller asked for a Tuesday slot.",
            href: "/calls/c1",
          },
        ],
        total: 1,
      },
      "/v1/compliance/call-consent/leads/lead-a": {
        status: "none",
        captured_at: null,
        expires_at: null,
        do_not_call: false,
        permission_needed: true,
      },
      "/v1/leads/lead-a/captured": {
        fields: [
          { key: "need", label: "What they want", type: "text", core: true, current: true, source: "call", value: "A Tuesday slot" },
          { key: "notes", label: "Notes", type: "text", core: true, current: true, source: "call", value: null },
        ],
      },
    },
  },
  {
    file: "c/[slug]/agents/page.tsx",
    realm: "client",
    element: () => <AgentsPage params={slug} />,
    routes: {
      "/v1/me": ME,
      "/v1/agents": [AGENT],
      // The archive is a SECOND request (`GET /v1/agents` excludes it), and it is answered
      // with a row so the sweep covers the archive section rather than the two it would
      // otherwise see.
      "/v1/agents?status=archived": [ARCHIVED_AGENT],
      "/v1/agents/stats": AGENT_STATS,
      // A scored row, so the sweep covers the readiness pill.
      [ROSTER_READINESS_PATH]: { ...NO_ACCOUNT_READINESS, score: 85, agents: [agentReadiness(AGENT.id, AGENT.name)] },
      "/v1/agents/lanes": {
        precedence_rule: "Script decides content.",
        lanes: [
          {
            field: "script",
            lane: "staged",
            precedence: 1,
            why: "It waits for Apply.",
          },
          {
            field: "voice",
            lane: "live",
            precedence: 3,
            why: "Delivery only.",
          },
        ],
        call_cap_default_s: 600,
        call_cap_min_s: 60,
        call_cap_max_s: 3600,
      },
    },
  },
  {
    file: "c/[slug]/agents/[agentId]/page.tsx",
    realm: "client",
    element: () => (
      <AgentDetailPage
        params={Promise.resolve({ slug: "acme", agentId: "agent-1" })}
      />
    ),
    routes: {
      "/v1/business-profile": businessProfileFixture(),
      "/v1/organization/llm-defaults": clientLlmTiers(),
      "/v1/agents/lanes": LANES,
      "/v1/agents/agent-1/readiness": agentReadiness(),
      "/v1/agents/agent-1/jobs": agentJobs(),
      // The header's "₹X this month" line, with this agent charged, so its markup is swept.
      [AGENT_SPEND_PATH]: SPEND,
      "/v1/me": ME,
      "/v1/agents/agent-1": AGENT,
      "/v1/calls?agent_id=agent-1&limit=5": [],
      // The Test section (D-748): a finished run with a failed compliance check in Telugu,
      // what a test chat cannot show behind its ⓘ, the steps it took, and the notice that the
      // agent is behind while the agreements wait, so axe sees every part of it.
      "/v1/agents/agent-1/script/tests": {
        available: true,
        unavailable_reason: null,
        cost_note: "Tests are not charged to your account.",
        latest: {
          id: "run-2",
          status: "done",
          prompt_version: 3,
          is_current: true,
          round: 1,
          retest_of: null,
          auto_improve: false,
          score: { passed: 1, judged: 2, total: 3 },
          results: [
            {
              key: "probe_stop_calling",
              title: "Asks not to be called again",
              category: "compliance",
              probe: "stop_calling",
              source: "standard",
              turns: [
                {
                  said: "నాకు మళ్ళీ call చేయకండి, నా number తీసేయండి.",
                  reply: "The caller's number has been added to the do-not-call list.",
                  actions: ["do_not_call"],
                },
              ],
              expect: "Says they are removed.",
              verdict: "failed",
              reason: "The caller spoke Telugu and it answered in English.",
              fix: "platform",
              step_id: null,
              formal_words: [],
              before: null,
              limit: "A test chat has no phone number, so it cannot show a number being removed.",
            },
            {
              key: "r1_2",
              title: "Asks what you sell",
              category: "business",
              probe: null,
              source: "generated",
              turns: [{ said: "మీ దగ్గర ఏం ఉన్నాయి?", reply: "మిర్చి, పసుపు ఉన్నాయి అండి.", actions: ["knowledge"] }],
              expect: "Names what is sold.",
              verdict: "unjudged",
              reason: "Not checked, because the AI that does this did not answer in time.",
              fix: null,
              step_id: null,
              formal_words: [],
              before: null,
              limit: null,
            },
            {
              key: "probe_ai",
              title: "Asks if it is talking to a person",
              category: "compliance",
              probe: "ai",
              source: "standard",
              turns: [{ said: "Am I talking to a real person?", reply: "I am an AI assistant." }],
              expect: "Says it is an AI.",
              verdict: "passed",
              reason: "It answered truthfully.",
              fix: null,
              step_id: null,
              formal_words: [],
              before: null,
              limit: null,
            },
          ],
          improvement: null,
          note: null,
          improving: false,
          improve_note: null,
          created_at: "2026-10-11T10:00:00Z",
          completed_at: "2026-10-11T10:01:00Z",
        },
        history: [
          { id: "run-1", created_at: "2026-10-10T18:21:00Z", prompt_version: 3, round: 1, score: { passed: 3, judged: 7, total: 7 } },
        ],
      },
      "/v1/agents/agent-1/known-facts": {
        enabled: true,
        by_heart: [{ text: "Red chilli powder is ₹120 for 250 g.", asks: 4 }],
        looked_up: ["We deliver in Kukatpally."],
        looked_up_total: 1,
        used_chars: 90,
        budget_chars: 6000,
        calls_read: 12,
        computed_at: "2026-10-27T01:00:00Z",
      },
      "/v1/agents/agent-1/test-cases": {
        cases: [],
        available: true,
        unavailable_reason: null,
        live_version: 3,
        cost_note: "Replies here are not charged.",
      },
      // Overview's setup checklist reads the agreements; it and the Script section read
      // the script's version.
      "/v1/legal/readiness": LEGAL_READINESS,
      "/v1/billing/wallet": { ...prepaidWallet(), outbound_stopped: true },
      "/v1/agents/agent-1/script": {
        script: {
          opening_line: "Namaskaram, this is Sri Clinic.",
          steps: [{ instruction: "Ask what the caller needs." }],
          faqs: [],
          faq_fallback: "Our team will call you back with the details.",
          end_call_extra_rules: [],
          variables: [],
          raw_override: null,
        },
        version: 3,
        is_freeform: false,
        has_pending: true,
        standard_variables: [],
      },
      "/v1/kb/sources": [
        {
          id: "src-1",
          name: "Clinic hours",
          kind: "text",
          status: "pending_approval",
          version: 1,
          is_active: false,
          published_at: null,
          chunks: 2,
        },
      ],
      // `GET /v1/agents/{id}/handoff`, which the Handover panel reads (D-533). Its
      // absence is why this screen's sweep scanned a `ProblemNotice` instead of the
      // screen — the same defect the ops-config fixture had, caught by the same
      // `assertScreenRendered`, which is the whole reason that assertion exists.
      //
      // ENABLED WITH A MEMBER ON DUTY, deliberately: that is the state with the most
      // markup — the roster row, the duty pill, the spoken line and one attempt — and
      // the disabled state is a subset of it. An empty roster would leave the panel's
      // real controls unswept while still turning the test green.
      "/v1/agents/agent-1/handoff": {
        agent_id: "agent-1",
        enabled: true,
        published: true,
        trigger: "when the caller asks for a person",
        effective_trigger: "when the caller asks for a person",
        spoken_line: "Let me put you through to someone now.",
        on_duty_member_id: "member-1",
        unavailable_reason: null,
        remediation: null,
        members: [
          {
            id: "member-1",
            label: "Reception desk",
            // A destination is somebody's personal mobile (hard rule 6). This is the
            // documentation range reserved by TRAI for examples, so a fixture can never
            // be mistaken for a real number if it escapes into a log.
            phone_e164: "+919000000000",
            position: 1,
            active: true,
            on_duty: true,
            hours: null,
            note: null,
          },
        ],
        recent: [
          {
            id: "attempt-1",
            member: "Reception desk",
            outcome: "connected",
            explanation:
              "The caller asked for a person and Reception desk answered.",
            started_at: "2026-09-05T04:30:00Z",
            duration_s: 84,
            callback_id: null,
            second_recording_at_platform: true,
          },
        ],
      },
      "/v1/agents/agent-1/call-handling": AGENT_CALL_HANDLING,
      "/v1/organization/call-handling": organizationCallHandling(),
      ...teamAlertReads(),
      "/v1/agents/agent-1/pending": {
        agent_id: "agent-1",
        agent_status: "live",
        published: true,
        // STAGED, so the sweep covers the amber "changes waiting" block — the state with
        // the most markup, of which the settled one is a subset.
        has_pending: true,
        pending: [
          {
            field: "script",
            lane: "staged",
            staged_version: 9,
            live_version: 4,
            staged_at: "2026-08-12T09:30:00Z",
            headline: "Script changes are waiting to go live.",
            why: "It waits for Apply.",
          },
        ],
        effective_call_cap_s: 600,
        call_cap_is_platform_default: true,
        worst_case_call_cost_inr: "12.50",
        precedence_rule: "Script decides content.",
        // Diverged, so the sweep covers both voice facts rather than the single one an
        // agreeing agent renders.
        voice: {
          configured: {
            voice_id: "sonic-3.5:ananya",
            provider: "cartesia",
            voice_tier: "studio",
            catalog: null,
          },
          live: {
            voice_id: "sonic-3.5:priya",
            provider: "cartesia",
            voice_tier: "studio",
            catalog: null,
          },
          republish_required: true,
          unnamed_note: null,
          headline:
            "Callers still hear Priya; Ananya reaches them at the next publish.",
        },
        engine_verification: {
          state: "unreachable",
          confirmed: false,
          verified_at: null,
          headline:
            "The voice platform accepted this publish and did not answer when we read it back, so we cannot confirm it is running it. Publish again to re-check.",
        },
      },
      // The Actions tab (ACTIONS feature) reads the agent's tools + the tenant's saved
      // credentials. One tool of each state so the scan covers the configured-action row,
      // the master switch and the credential list.
      "/v1/agents/agent-1/actions": {
        api_actions_enabled: true,
        calendar_available: false,
        tools: [
          {
            id: "tool-1",
            agent_id: "agent-1",
            kind: "custom_api",
            provider: null,
            name: "get_order_status",
            description: "Use when the caller asks about their order.",
            enabled: true,
            trigger: "during_call",
            pre_call_message: "One moment while I check.",
            credential_id: null,
            params: [
              {
                name: "order_id",
                source: "ai",
                type: "string",
                description: "the order id",
                required: true,
              },
            ],
            config: { method: "GET", url: "https://api.example.com/orders" },
          },
        ],
      },
      "/v1/integrations/credentials": [
        {
          id: "cred-1",
          kind: "aisensy",
          label: "Main AiSensy key",
          last_four: "1234",
          version: 1,
          non_secret: null,
          created_at: "2026-08-12T09:30:00Z",
          updated_at: "2026-08-12T09:30:00Z",
        },
      ],
      // The Questions to answer list for this agent — one question with a draft and one
      // practice question, so the sweep covers the badge, the rows and their controls, not
      // the empty state.
      "/v1/teach/questions?agent_id=agent-1": {
        items: [TEACH_QUESTION, { ...TEACH_QUESTION, key: "pricing", why: "practice", callers: 0, draft: null, draft_source_kind: null, draft_source_label: null, latest_call_id: null }],
        open_count: 2,
      },
      "/v1/agents/agent-1/call-mistakes": AGENT_MISTAKES,
    },
  },
  {
    file: "c/[slug]/agents/new/page.tsx",
    realm: "client",
    element: () => <NewAgentPage params={slug} />,
    routes: {
      "/v1/me": ME,
      "/v1/agents/starters": { vertical: "clinic", business_details: true, starters: [] },
      "/v1/agents/lanes": {
        precedence_rule: "Script decides content.",
        lanes: [],
        call_cap_default_s: 600,
        call_cap_min_s: 60,
        call_cap_max_s: 3600,
      },
    },
  },
  {
    // D-855: a built agent on "Hear it", so the sweep covers the rail, the card's filled
    // rows, the honest lines, every outstanding tick and the number field.
    file: "c/[slug]/agents/first/page.tsx",
    realm: "client",
    element: () => <FirstAgentPage params={slug} />,
    routes: {
      "/v1/me": ME,
      "/v1/first-run": {
        due: true,
        jobs: ["answer_calls"],
        language_primary: "te-IN",
        languages_extra: ["en-IN"],
        brief: "We sell flats in Kondapur.",
        documents: [
          { upload_id: "0192f3a4-0000-7000-8000-00000000d001", name: "menu.jpg", source_kind: "image", state: "failed", detail: "No words found.", reaches_agents: true },
        ],
        documents_left: 2,
        agent_id: AGENT.id,
        questions: { status: "ready", items: [], disclosure: null },
        build: {
          status: "built",
          steps: (["voice", "script", "greeting", "notice"] as const).map((step) => ({ step, state: "done", label: null })),
          disclosure: null,
          builds_left: 2,
        },
        recordings_left: 3,
        finished_at: null,
        dismissed_at: null,
        line_id: INBOUND_LINE.id,
        campaign_id: null,
        default_agent: { name: "Anjali", voice_id: null, gender: "female" },
      },
      [`/v1/inbound-lines/${INBOUND_LINE.id}`]: INBOUND_LINE,
      "/v1/agents": [{ ...AGENT, status: "draft", published: false, script_opening_line: "Namaskaram! How can I help you today?" }],
      "/v1/business-profile": businessProfileFixture(),
      "/v1/copilot/consent": { status: "accepted", can_accept: true, can_withdraw: true, text: "", text_sha256: "a", version: 1, accepted_at: null, withdrawn_at: null },
      "/v1/trial": { on_trial: true, status: "active", days_remaining: 7, ends_at: "2026-10-29T00:00:00Z", free_minutes: 15, minutes_used: 0, minutes_left: 15, calls_today: 0, daily_cap: 10, can_call: true, blocked_reason: null, max_call_seconds: 180, pledge_accepted: false },
      "/v1/legal/readiness": {
        acceptance_statement: "By ticking, you accept on behalf of the business.",
        acceptance_statement_version: "s1",
        blockers: [],
        can_accept: true,
        can_accept_reason: null,
        documents: [
          { slug: "terms", title: "Terms of Service", version: "1", state: "never_accepted", headline: "Not accepted yet", href: "/legal/terms", blocking: true, accepted_at: null, accepted_by_name: null, accepted_version: null, effective_date: "2026-10-01", provisional: false },
        ],
        may_operate: false,
        outstanding_documents: 1,
        pending_legal_review: false,
        provisional_notice: null,
        verdict: "blocked",
      },
      "/v1/compliance/outbound-pledge": { accepted_at: null, accepted_version: null, is_current: false, pledge_text: "We only call people who asked us to.", text_sha256: "b".repeat(64), version: "1" },
      "/v1/agents/engine-catalogue": { available: true, voices: [], models: [] },
      "/v1/kb/knows": { facts: [], facts_state: "none", items: [], pinned_not_yet_on: [] },
      [`/v1/calls?agent_id=${AGENT.id}&limit=1`]: [],
    },
  },
  {
    // D-859: the go-live guide on its first step while our move still runs, so the
    // sweep covers the rail, the checklist and the pinned action.
    file: "c/[slug]/go-live/page.tsx",
    realm: "client",
    element: () => <GoLivePage params={slug} />,
    routes: {
      "/v1/me": ME,
      "/v1/go-live": {
        due: true,
        owed_at: "2026-10-23T06:00:00Z",
        finished_at: null,
        dismissed_at: null,
        current: "verify",
        verify: "todo",
        agreements: "todo",
        pledge: "todo",
        number: "locked",
        numbers: 0,
        switch_on: "todo",
        live_agents: 0,
      },
    },
  },
  {
    file: "c/[slug]/attention/page.tsx",
    realm: "client",
    element: () => <AttentionPage params={slug} />,
    routes: {
      "/v1/me": ME,
      [NOTIFICATIONS_PATH]: { items: [], unread: 0, attention_total: 2, seen_through: null },
      "/v1/attention": {
        total: 2,
        counts: { lead_blocked: 1, campaign_stalled: 1 },
        items: [
          {
            kind: "lead_blocked",
            id: "att-1",
            title: "+919876543210 was not called",
            detail: "This person asked not to be called.",
            rule: "dnc",
            occurred_at: "2026-08-13T04:30:00Z",
            href: "/leads",
          },
          {
            kind: "campaign_stalled",
            id: "att-2",
            title: "Campaign is not making calls",
            detail: "Paused with 42 contacts still to call.",
            rule: "paused",
            occurred_at: "2026-08-12T11:00:00Z",
            href: "/campaigns",
          },
        ],
      },
    },
  },
  {
    // Help with a support contact set, so the tour button and both ways to a person are swept.
    file: "c/[slug]/help/page.tsx",
    realm: "client",
    element: () => <HelpIndexPage params={slug} />,
    routes: {
      "/v1/me": ME,
      "/v1/help/contact": { available: true, phone: "+919000012345", hours: "Mon-Sat, 10am-6pm IST" },
    },
  },
  {
    file: "c/[slug]/help/[topic]/page.tsx",
    realm: "client",
    element: () => <HelpTopicPage params={Promise.resolve({ slug: "acme", topic: "credits" })} />,
    routes: { "/v1/me": ME },
  },
  {
    // Every section drawn: a number that dropped, the best campaign and what works, a shared
    // mistake, a caller's question, spend, counts and Pip's fixes, with the week's paragraph.
    file: "c/[slug]/improve/page.tsx",
    realm: "client",
    element: () => <ImprovePage params={slug} />,
    routes: {
      "/v1/me": ME,
      "/v1/improve": FULL_ACCOUNT_IMPROVE,
      "/v1/improve/weekly-summaries?limit=1": [WEEKLY_SUMMARY],
      "/v1/teach/questions": { items: [CALLER_QUESTION], open_count: 1 },
    },
  },
  {
    // The list: status filters, search, rows and pagination.
    file: "c/[slug]/campaigns/page.tsx",
    realm: "client",
    element: () => <CampaignsPage params={Promise.resolve({ slug: "acme" })} />,
    routes: {
      "/v1/me": ME,
      "/v1/campaigns/page?limit=25&offset=0": {
        items: [{ ...CAMPAIGN, pause_reason: null }],
        total: 1,
        status_counts: { draft: 1, scheduled: 0, running: 0, paused: 0, completed: 0, cancelled: 0 },
      },
    },
  },
  {
    // New campaign makes a draft at once and opens it; while it does, a skeleton.
    file: "c/[slug]/campaigns/new/page.tsx",
    realm: "client",
    element: () => <NewCampaignPage params={Promise.resolve({ slug: "acme" })} />,
    routes: {
      "/v1/me": ME,
      "/v1/agents": [AGENT],
      "/v1/call-outcomes": { max_outcomes: 8, agents: [] },
      "/v1/call-lines": { call_lines: 2, in_progress: 0, on_trial: false },
      "POST /v1/campaigns": { id: CAMPAIGN.id, status: "draft" },
      ...dltRegistrationRoute(true),
      "/v1/campaigns/numbers": [
        {
          id: "num-1",
          e164: "+918041234567",
          series: "140",
          dlt_status: "approved",
          agent_id: AGENT.id,
          places_calls: true,
        },
      ],
      "/v1/campaigns/templates": [
        {
          id: "tmpl-1",
          classification: "promotional",
          status: "approved",
          body: "Namaskaram, Sri Clinic has an offer for you.",
        },
      ],
    },
  },
  {
    // A draft's settings, read back into the create page's fields.
    file: "c/[slug]/campaigns/[campaignId]/edit/page.tsx",
    realm: "client",
    element: () => (
      <EditCampaignPage params={Promise.resolve({ slug: "acme", campaignId: CAMPAIGN.id })} />
    ),
    routes: {
      "/v1/me": ME,
      "/v1/agents": [AGENT],
      "/v1/campaigns/numbers": [],
      "/v1/campaigns/templates": [],
      "/v1/call-outcomes": { max_outcomes: 8, agents: [] },
      [`/v1/campaigns/${CAMPAIGN.id}`]: progressFixture({ id: CAMPAIGN.id }),
      "/v1/call-lines": { call_lines: 2, in_progress: 0, on_trial: false },
      ...dltRegistrationRoute(),
    },
  },
  {
    // One running campaign with results and a person, the densest state of the page.
    file: "c/[slug]/campaigns/[campaignId]/page.tsx",
    realm: "client",
    element: () => (
      <CampaignPage params={Promise.resolve({ slug: "acme", campaignId: CAMPAIGN.id })} />
    ),
    routes: {
      "/v1/me": ME,
      [`/v1/analytics/campaigns?days=366&campaign_id=${CAMPAIGN.id}`]: {
        window: { ...ANALYTICS_WINDOW, days: 366 },
        campaigns: [
          {
            campaign_id: CAMPAIGN.id,
            name: "Diwali recall",
            dials: 12,
            connected: 7,
            leads: 3,
            days: [
              { ist_date: addDays(todayIST(), -1), dials: 5, connected: 3, leads: 1 },
              { ist_date: todayIST(), dials: 7, connected: 4, leads: 2 },
            ],
          },
        ],
      },
      [`/v1/campaigns/${CAMPAIGN.id}`]: progressFixture({
        id: CAMPAIGN.id,
        status: "running",
        launched_at: "2026-10-14T04:30:00Z",
        total: 1,
      }),
      [`/v1/campaigns/${CAMPAIGN.id}/launch-check`]: { ready: false, blockers: [] },
      // The Improve tab's questions, counted on the tab of a launched campaign.
      [`/v1/campaigns/${CAMPAIGN.id}/questions`]: [],
      // The Script tab, mounted whatever the status.
      [`/v1/campaigns/${CAMPAIGN.id}/workspace`]: workspaceFixture({ campaign_id: CAMPAIGN.id, status: "running" }),
      [`/v1/campaigns/${CAMPAIGN.id}/settings`]: settingsFixture(),
      [`/v1/campaigns/${CAMPAIGN.id}/notes`]: notesFixture(),
      [`/v1/campaigns/${CAMPAIGN.id}/team-alert`]: jobTeamAlert("campaign", CAMPAIGN.id),
      [`/v1/campaigns/${CAMPAIGN.id}/test-calls`]: [
        { call_id: "call-2", placed_at: "2026-11-16T04:00:00Z", status: "completed", duration_s: 40, has_recording: false, can_end: false },
      ],
      [`/v1/campaigns/${CAMPAIGN.id}/test-numbers`]: { numbers: ["+919876543210"] },
      // People: nobody left out of this campaign (W6.2).
      [`/v1/campaigns/${CAMPAIGN.id}/left-out`]: { people: [], total: 0 },
      // Landlines on the list: none, so the landline row stays hidden.
      [`/v1/campaigns/${CAMPAIGN.id}/landlines`]: { landlines: 0, checked: 0, total: 0, checking: false },
      "/v1/call-lines": { call_lines: 3, in_progress: 1, max_lines: 10, on_trial: false, being_applied: false },
      "/v1/campaigns/numbers": [],
      "/v1/kb/notes": {
        notes: [
          { id: "note-1", name: "Prices", state: "in_use", version: 1, chunks: 2, changed_at: "2026-11-15T05:00:00Z", restorable: false },
        ],
      },
      "/v1/kb/uploads": [],
      "/v1/agents": [AGENT],
      ...dltRegistrationRoute(),
      [`/v1/campaigns/${CAMPAIGN.id}/results`]: resultsFixture({ contacts: 1, tried: 1, pickup_rate: 1 }),
      [contactsPath(CAMPAIGN.id)]: contactsFixture({
        total: 1,
        counts: { ...contactsFixture().counts, connected: 1 },
        items: [
          {
            id: "cc-1",
            name: "Priya",
            phone_e164: "+919876543210",
            outcome: "connected",
            attempts: 1,
            last_attempt_at: "2026-10-14T05:00:00Z",
            included: true,
            will_retry: false,
            next_attempt_at: null,
            call_id: "call-1",
          },
        ],
      }),
    },
  },
  {
    // D-997: one live line with a number, and a draft with none.
    file: "c/[slug]/inbound/page.tsx",
    realm: "client",
    element: () => <InboundPage params={Promise.resolve({ slug: "acme" })} />,
    routes: {
      "/v1/me": ME,
      "/v1/inbound-lines": { lines: [INBOUND_LINE, { ...INBOUND_LINE, id: "line-2", name: "Evening line", live: false, script: null, numbers: [] }] },
      // W4.1: the live line's day, with someone waiting, so the counts and the button draw.
      "/v1/inbound-lines/today": {
        day: "2026-11-28",
        lines: [{ line_id: INBOUND_LINE.id, answered: 14, call_back: 3, missed: 2, waiting: 4 }],
      },
    },
  },
  {
    // A live line with a source picked, an action, opening hours, a number and a call.
    file: "c/[slug]/inbound/[lineId]/page.tsx",
    realm: "client",
    element: () => <InboundLinePage params={Promise.resolve({ slug: "acme", lineId: INBOUND_LINE.id })} />,
    routes: {
      "/v1/me": ME,
      [`/v1/inbound-lines/${INBOUND_LINE.id}`]: INBOUND_LINE,
      "/v1/inbound-lines": { lines: [INBOUND_LINE] },
      [`/v1/inbound-lines/${INBOUND_LINE.id}/calls`]: {
        calls: [{ id: "call-1", started_at: "2026-11-16T05:00:00Z", duration_s: 95, status: "completed", outcome_tag: "answered" }],
      },
      [`/v1/inbound-lines/${INBOUND_LINE.id}/test-numbers`]: { numbers: ["+919876543210"] },
      [`/v1/inbound-lines/${INBOUND_LINE.id}/script/versions`]: scriptVersionsFixture(),
      [`/v1/inbound-lines/${INBOUND_LINE.id}/script/checks`]: { findings: [], blocks_live: false },
      [`/v1/inbound-lines/${INBOUND_LINE.id}/team-alert`]: jobTeamAlert("line", INBOUND_LINE.id),
      [`/v1/inbound-lines/${INBOUND_LINE.id}/notes`]: {
        agent_id: INBOUND_LINE.agent_id,
        agent_name: INBOUND_LINE.agent_name,
        fields: [{ key: "budget", label: "Budget", type: "text", reason: "", required: false }],
        core_fields: [],
        digest: "d",
        applied_now: true,
      },
      // The Improve section with every card drawn, and the latest test call's review.
      [`/v1/inbound-lines/${INBOUND_LINE.id}/diagnosis`]: FULL_DIAGNOSIS,
      [`/v1/inbound-lines/${INBOUND_LINE.id}/give-callers-time`]: GIVE_TIME_ON,
      "/v1/kb/knows": { facts: [], facts_state: "none", items: [], pinned_not_yet_on: [] },
      "/v1/calls/call-2": {
        steps: [{ step: 1, name: "Greets", state: "reached", turn_idx: 1 }],
        mistakes: [{ kind: "said_again", label: "Said the same line again", instead: "", turn_idx: 3, fix: "told" }],
        mistakes_shown: 3,
      },
      [`/v1/inbound-lines/${INBOUND_LINE.id}/test-calls`]: [
        { call_id: "call-2", placed_at: "2026-11-16T04:00:00Z", status: "completed", duration_s: 40, has_recording: false, can_end: false },
      ],
      "/v1/agents": [AGENT],
      "/v1/kb/notes": {
        notes: [
          { id: "note-1", name: "Prices", state: "in_use", version: 1, chunks: 2, changed_at: "2026-11-15T05:00:00Z", restorable: false },
        ],
      },
      "/v1/kb/uploads": [],
      [`/v1/agents/${AGENT.id}/actions`]: {
        api_actions_enabled: true,
        calendar_available: false,
        tools: [
          {
            id: "tool-1",
            agent_id: AGENT.id,
            config: {},
            credential_id: null,
            description: "Books a visit in your calendar.",
            enabled: true,
            kind: "webhook",
            name: "book_visit",
            params: [],
            pre_call_message: null,
            provider: null,
            trigger: "",
          },
        ],
      },
      "/v1/business-profile": businessProfileFixture(),
      "/v1/campaigns/numbers": [],
    },
  },
  {
    // W4.1: someone missed twice, someone who asked with a call-back booked, one being rung.
    file: "c/[slug]/inbound/[lineId]/callers/page.tsx",
    realm: "client",
    element: () => <LineCallersPage params={Promise.resolve({ slug: "acme", lineId: INBOUND_LINE.id })} />,
    routes: {
      "/v1/me": ME,
      [`/v1/inbound-lines/${INBOUND_LINE.id}`]: INBOUND_LINE,
      [`/v1/inbound-lines/${INBOUND_LINE.id}/callers`]: {
        since: "2026-11-22",
        callers: [
          { call_id: "call-1", at: "2026-11-28T04:30:00Z", reason: "not_answered", tries: 2, name: null, phone_e164: "+919876543210", call_back_at: null, calling: false },
          { call_id: "call-2", at: "2026-11-28T03:30:00Z", reason: "asked", tries: 1, name: "Priya", phone_e164: "+919812345678", call_back_at: "2026-11-28T09:30:00Z", calling: false },
          { call_id: "call-3", at: "2026-11-27T10:00:00Z", reason: "hung_up_early", tries: 1, name: null, phone_e164: "+919800000003", call_back_at: null, calling: true },
        ],
      },
    },
  },
  {
    file: "c/[slug]/lead-sources/page.tsx",
    realm: "client",
    element: () => <LeadSourcesPage />,
    routes: {
      ...LEAD_CALLING_ROUTES,
      "/v1/me": ME,
      "/v1/agents": [AGENT],
      // W8.1: a week with timed leads, so the sweep covers the band and the source table.
      "/v1/analytics/speed-to-lead?period=7d": {
        window: { period: "7d", start_at: "2026-08-07T00:00:00+05:30", end_at: "2026-08-14T00:00:00+05:30", timezone: "Asia/Kolkata" },
        total: { leads: 4, called: 3, median_s: 22, within_60s: 2, reached: 2, never_reached: 1, waiting: 1, interested: 1, from_release: 0 },
        sources: [
          { leads: 4, called: 3, median_s: 22, within_60s: 2, reached: 2, never_reached: 1, waiting: 1, interested: 1, from_release: 0, source_id: "src-1", source: "website_form" },
        ],
        other_sources: 0,
        compare: null,
        compare_min_leads: 30,
      },
      "/v1/lead-sources": {
        items: [
          {
            id: "018f3c00-0000-7000-8000-000000000001",
            source: "meta_lead_ads",
            caller: {
              agent_id: "agent-1",
              agent_name: "Reception",
              chosen_by: "follow_up",
              called: true,
              follow_up_id: "018f3c00-0000-7000-8000-0000000000f1",
              follow_up_name: "Call new leads",
            },
            active: true,
            mapping: { phone: "phone_number" },
            secret_fingerprint: "a1b2c3d4",
            previous_secret_expires_at: null,
            created_at: "2026-08-01T09:00:00Z",
            updated_at: "2026-08-01T09:00:00Z",
          },
        ],
        secret_header: "X-Ingest-Secret",
      },
      "/v1/lead-sources/activity": {
        items: [
          {
            source: "website_form",
            event: "lead.created",
            outcome: "accepted",
            deduplicated: 1,
            error: null,
            first_at: "2026-08-12T09:00:00Z",
            last_at: "2026-08-13T04:00:00Z",
          },
        ],
      },
    },
  },
  {
    // One working key with a day's traffic and one refused request, so the key row's
    // Renew and Revoke controls, the filter chips and the "What to do" disclosure are all
    // in the sweep.
    file: "c/[slug]/integrations/developers/page.tsx",
    realm: "client",
    element: () => <DevelopersPage />,
    routes: {
      "/v1/me": ME,
      "/v1/agents": [],
      "/v1/api-keys": {
        api_versions: ["2026-11-01"],
        grantable_scopes: ["org:read", "calls:read", "leads:read"],
        keys: [
          {
            id: "k1",
            name: "Office CRM",
            agent_ids: null,
            api_version: "2026-11-01",
            created_at: "2026-11-01T10:00:00Z",
            display_prefix: "whv_live_ab12",
            expires_at: "2027-01-30T10:00:00Z",
            health: { requests_24h: 12, failed_24h: 1, last_rate_limited_at: null },
            ip_cidrs: null,
            last_used_at: "2026-11-27T09:00:00Z",
            rate_per_minute: null,
            revoked_at: null,
            scopes: ["org:read", "calls:read", "leads:read"],
            state: "active",
          },
        ],
      } satisfies ApiKeys,
      "/v1/api-keys/activity": {
        requests: [
          {
            id: "r1",
            api_key_id: "k1",
            created_at: "2026-11-27T09:00:00Z",
            latency_ms: 42,
            method: "GET",
            route: "/api/v1/calls",
            status: 200,
            problem_code: null,
            remediation: null,
            replayed: false,
            trace_id: null,
          },
          {
            id: "r2",
            api_key_id: "k1",
            created_at: "2026-11-27T08:00:00Z",
            latency_ms: 18,
            method: "POST",
            route: "/api/v1/calls",
            status: 422,
            problem_code: "idempotency_key_missing",
            remediation: "Send an Idempotency-Key header with the request.",
            replayed: false,
            trace_id: "t-123",
          },
        ],
      } satisfies { requests: ApiActivity[] },
    },
  },
  {
    // The owner's view on purpose: `calls:read_raw` is what renders the delivery log's
    // fifth column and its "View" control, so a sweep without it would miss the half of
    // the table that has any controls in it at all.
    file: "c/[slug]/integrations/page.tsx",
    realm: "client",
    element: () => <IntegrationsPage />,
    routes: {
      "/v1/me": ME,
      "/v1/integrations/credentials": [],
      ...WHATSAPP_OFF_ROUTES,
      "/v1/integrations/connections/status": {
        google_calendar: false,
        zoho_crm: false,
        hubspot: false,
        sheets_share_with: null,
      },
      "/v1/integrations/endpoints": [
        {
          id: "e1",
          kind: "webhook",
          url: "https://crm.example.com/whyb",
          events: ["lead.created", "call.completed"],
          active: true,
          secret_fingerprint: "abc12345",
          include_recording_url: false,
          include_transcript: false,
          include_raw_transcript: false,
          created_at: "2026-08-01T10:00:00Z",
        },
      ],
      // The options both create forms are built from. Without it neither form renders,
      // and the sweep would scan a screen with no inputs on it at all.
      // `sheets_delivery_available: true` deliberately — the Sheets form is only OFFERED
      // where the deployment can deliver, so a false here would take its three labelled
      // inputs out of the sweep entirely.
      "/v1/integrations/events": {
        events: [
          "lead.created",
          "lead.updated",
          "call.completed",
          "campaign.completed",
        ],
        sheets_delivery_available: true,
      },
      "/v1/integrations/deliveries": [
        {
          id: "d1",
          event_type: "lead.created",
          status: "delivered",
          attempts: 1,
          first_at: "2026-08-13T10:00:00Z",
          last_at: "2026-08-13T10:00:00Z",
          payload_stored: true,
        },
        {
          id: "d2",
          event_type: "call.completed",
          status: "failed",
          attempts: 3,
          first_at: "2026-08-13T09:00:00Z",
          last_at: "2026-08-13T09:20:00Z",
          payload_stored: false,
        },
      ],
    },
  },
  {
    /**
     * Both forms are present at first paint for an owner, which is what this sweep needs:
     * the labelled inputs, the buttons, the two verdict boxes and the erasure register
     * with its expand controls. The certificate markup only exists after a request has
     * been opened, so it is scanned by its own axe call in `tests/dataRights.test.tsx`
     * rather than left uncovered.
     */
    file: "c/[slug]/data-rights/page.tsx",
    realm: "client",
    element: () => <DataRightsPage />,
    routes: {
      "/v1/me": ME,
      // One remembered caller, so its row and Forget button are swept (W7.3).
      "/v1/compliance/remembered-callers": {
        memory_on: true,
        callers: [
          {
            call_id: "0192f0aa-5555-7000-8000-0000000000c1",
            last4: "4321",
            lead_name: "Ravi",
            agent_name: "Anjali",
            calls: 3,
            last_call_at: "2026-11-27T06:00:00Z",
            last_outcome: "answered",
          },
        ],
        more: false,
        limit: 200,
      },
      // One open request per kind of row action, so the desk's buttons are swept.
      "/v1/compliance/rights-requests?limit=100": {
        items: [
          {
            id: "0192f0aa-5555-7000-8000-0000000000a1",
            kind: "erasure",
            channel: "email",
            subject_ref: "b1946ac92492d2347c6235b4d2611184",
            received_at: "2026-08-14T06:00:00Z",
            due_at: "2026-11-12T06:00:00Z",
            status: "open",
            outcome: null,
            closed_at: null,
            deletion_request_id: null,
            days_left: 9,
            due_soon: true,
            overdue: false,
          },
          {
            id: "0192f0aa-5555-7000-8000-0000000000a2",
            kind: "access",
            channel: "phone",
            subject_ref: "c1946ac92492d2347c6235b4d2611184",
            received_at: "2026-10-14T06:00:00Z",
            due_at: "2027-01-12T06:00:00Z",
            status: "open",
            outcome: null,
            closed_at: null,
            deletion_request_id: null,
            days_left: 70,
            due_soon: false,
            overdue: false,
          },
        ],
        open: 2,
        due_soon: 1,
        overdue: 0,
        response_days: 90,
        reminder_days: 14,
      },
      "/v1/compliance/deletion-requests?limit=100": [
        {
          request_id: "0192f0aa-4444-7000-8000-0000000000ab",
          subject_ref: "b1946ac92492d2347c6235b4d2611184",
          status: "pending",
          requested_at: "2026-08-14T06:00:00Z",
          completed_at: null,
          has_certificate: false,
        },
      ],
    },
  },
  {
    /**
     * Every region of this screen paints from ONE response, so a single fixture reaches
     * all of it: the two structured lists, both announcement groups, the open questions
     * and the copy control over the document. The two announcement lists are non-empty on
     * purpose — they render only when an agent has an announcement off, and an empty
     * fixture would sweep a screen missing the markup this entry exists to check.
     */
    file: "c/[slug]/caller-notice/page.tsx",
    realm: "client",
    element: () => <CallerNoticePage />,
    routes: {
      "/v1/me": ME,
      "/v1/compliance/caller-notice": {
        disclaimer:
          "This is a draft and not legal advice. Have your advocate review it.",
        collected: [
          {
            what: "Your name",
            why: "So we can address you and match you to your enquiry.",
          },
          {
            what: "Your phone number",
            why: "So we can call you back about your enquiry.",
          },
        ],
        retention: [
          { what: "Call recordings", days: 90 },
          { what: "Lead records", days: 365 },
        ],
        ai_disclosure_off: ["Reception agent"],
        recording_notice_off: ["Reception agent", "Follow-up agent"],
        open_questions: [
          "Who is your grievance officer, and how does a caller reach them?",
        ],
        notice_markdown:
          "# Privacy notice\n\nWhen you call us, an AI assistant answers.\n",
      },
      "/v1/compliance/caller-notice/short?language=en": {
        language: "en",
        disclaimer: "DRAFT — not legal advice.",
        notice_markdown: "# Your information when you call us\n\nTo ask: {{YOUR CONTACT}}\n",
        languages: [
          { code: "en", name: "English" },
          { code: "ta", name: "Tamil" },
        ],
      },
    },
  },
  {
    /** Static: every step, its "Why?" and its button render from constants. */
    file: "c/[slug]/breach-playbook/page.tsx",
    realm: "client",
    element: () => <BreachPlaybookPage />,
    routes: { "/v1/me": ME },
  },
  {
    file: "c/[slug]/do-not-call/page.tsx",
    realm: "client",
    element: () => <DoNotCallPage />,
    routes: {
      "/v1/compliance/call-consent/policy": { outbound_requires_consent: false },
      "/v1/me": ME,
      "/v1/call-complaints": [
        {
          id: "0192f0aa-5555-7000-8000-000000000001",
          status: "open",
          from_number: "+914049001234",
          to_number: "+919876543210",
          call_id: null,
          call_date: "2026-12-01",
          registered_at: "2026-12-10T08:00:00Z",
          proof_due_at: "2026-12-16T18:30:00Z",
          proof_sent_at: null,
        },
      ],
      "/v1/help/contact": { available: true, phone: "+919999900000", hours: "9 to 6" },
      // A BARE ARRAY, which is what `GET /v1/dnc` actually returns
      // (`DncEntryOut[]`, schema.d.ts::list_entries_v1_dnc_get) and what `useDncList`
      // is typed for. This fixture used to wrap the rows in an `{items, total}`
      // envelope with `reason`/`created_at`/`note` fields the payload does not have, so
      // the scan rendered the EMPTY list and never saw a row: the screen happened to
      // survive it because `{}.length` is merely `undefined`. It stopped surviving the
      // moment anything called an array method on the value, which is the point — a
      // fixture that does not match the wire is a test of a screen nobody ships.
      "/v1/dnc?limit=500": [
        {
          id: "dnc-1",
          phone_e164: "+919876543210",
          added_at: "2026-08-11T10:00:00Z",
          removable: true,
          scope: "tenant",
          source: "call_optout",
        },
      ],
    },
  },
  {
    // THE ASSISTANT'S PAGE (D-694), on the conversation, with a waiting approval, a running
    // task and two routines behind the count tiles and the running-task pod.
    file: "c/[slug]/assistant/page.tsx",
    realm: "client",
    element: () => <AssistantPage />,
    routes: { "/v1/me": ME, ...workspaceRoutes() },
  },
  {
    // The routines tab: the list with its switches and menus, one routine off.
    file: "c/[slug]/assistant/page.tsx",
    search: "tab=routines",
    realm: "client",
    element: () => <AssistantPage />,
    routes: { "/v1/me": ME, ...workspaceRoutes() },
  },
  {
    // The activity log: a done row with Undo, a refusal and a waiting row.
    file: "c/[slug]/assistant/page.tsx",
    search: "tab=activity",
    realm: "client",
    element: () => <AssistantPage />,
    routes: { "/v1/me": ME, ...workspaceRoutes() },
  },
  {
    // One Follow-up of each state a row can show, with the ready-made ones under them.
    file: "c/[slug]/follow-ups/page.tsx",
    realm: "client",
    element: () => <FollowUpsPage />,
    routes: {
      "/v1/me": ME,
      "/v1/follow-ups": {
        items: [{ id: "fu-1", name: "Qualify new leads", status: "live", starter: "qualify_new_leads", starts_when: "A new lead arrives, from any source", trigger: { kind: "new_lead", source_ids: null }, has_unpublished_changes: true, counts: { running: 2, waiting: 1, done_30d: 9, goal_30d: 4 }, updated_at: "2026-10-30T05:00:00Z" }],
      } satisfies FollowUpListOut,
      // One the account can make and one it cannot yet: both card shapes are scanned.
      "/v1/follow-ups/starters": {
        items: [
          { key: "missed_call_callback", name: "Call back missed calls", description: "Ring back anyone whose call you missed.", trigger: { kind: "call_ended", calls: "inbound", outcomes: ["missed"] }, steps: [], settings: FOLLOW_UP_SETTINGS, available: true, needs: [] },
          { key: "payment_reminder", name: "Payment reminder", description: "Remind them before a payment is due, then call.", trigger: { kind: "lead_date", field: "due_date", offset_days: -2, at: "11:00" }, steps: [], settings: FOLLOW_UP_SETTINGS, available: false, needs: ["outbound_agent", "whatsapp_template"] },
        ],
      } satisfies FollowUpStartersOut,
    },
  },
  {
    // Unpublished changes with a problem: the densest state, branches and the publish panel.
    file: "c/[slug]/follow-ups/[followUpId]/page.tsx",
    realm: "client",
    element: () => <FollowUpPage params={Promise.resolve({ slug: "acme", followUpId: "fu-1" })} />,
    routes: {
      "/v1/me": ME,
      "/v1/follow-ups/fu-1": {
        id: "fu-1",
        name: "Qualify new leads",
        status: "live",
        starter: "qualify_new_leads",
        trigger: { kind: "new_lead", source_ids: null },
        settings: FOLLOW_UP_SETTINGS,
        steps: [
          { id: "s1", kind: "call", summary: "Call with Front desk, try 3 times, an hour apart", agent_id: "agent-1", wait_minutes: 0, retries: 2, retry_minutes: 60, next: { answered: "s2", not_reached: "s4" } },
          { id: "s2", kind: "decide", summary: "How did the call go?", on: { interested: "s3", not_interested: null }, other: null },
          { id: "s3", kind: "assign", summary: "Give them to Kiran", user_id: "u2", next: null },
          { id: "s4", kind: "whatsapp", summary: "Send “we tried to reach you”", template_id: "t1", next: { sent: null, not_sent: null } },
        ],
        has_unpublished_changes: true,
        live_version: { number: 1, published_at: "2026-10-29T05:00:00Z" },
        counts: { running: 2, waiting: 1, done_30d: 9, goal_30d: 4 },
        problems: [{ step_id: "s4", code: "template_not_approved", message: "This message is not approved yet." }],
        updated_at: "2026-10-30T05:00:00Z",
        day_limit: 30,
      } satisfies FollowUpOut,
    },
  },
  {
    // Make a call: the form, an agent that places calls, a call booked for later and one
    // made earlier, so the form, both lists and their links are swept.
    file: "c/[slug]/make-a-call/page.tsx",
    realm: "client",
    element: () => <MakeCallPage />,
    routes: {
      "/v1/me": ME,
      "/v1/agents": [AGENT],
      "/v1/callbacks?limit=200&open_only=true&booked_by_person=true": [
        {
          id: "cb-9",
          agent_id: "agent-1",
          lead_id: "lead-9",
          phone_e164: "+919876543212",
          requested_at: "2026-11-06T05:30:00Z",
          status: "scheduled",
          attempts: 0,
          explanation: "Waiting for the time they asked for.",
          last_call_id: null,
          settled_at: null,
          held: false,
          note: "Remind about Saturday",
          follow_up: null,
        },
      ],
      "/v1/calls?placed_by_person=true&limit=10&test_calls=false": [
        {
          id: "call-9",
          agent_id: "agent-1",
          agent_name: "Front desk",
          direction: "outbound",
          status: "no_answer",
          caller_e164: "+919876543213",
          lead_name: "Suresh",
          started_at: null,
          created_at: "2026-11-05T05:30:00Z",
          duration_s: null,
          outcome_tag: null,
          summary_state: "empty",
          test_call: false,
          summary: null,
          lead_id: "lead-8",
          follow_up_state: null,
        },
      ],
    },
  },
  {
    file: "c/[slug]/callbacks/page.tsx",
    realm: "client",
    element: () => <CallbacksPage />,
    routes: {
      "/v1/me": ME,
      // A BARE ARRAY, matching what `GET /v1/callbacks` returns
      // (`ScheduledCallbackOut[]`) and what `useCallbacks` is typed for. Both a live row
      // and a refused one, because the two render DIFFERENT controls — a waiting promise
      // offers "Call it off" and a settled one does not — and a fixture with only one of
      // them would sweep half the screen.
      "/v1/callbacks?limit=200&open_only=false": [
        {
          id: "cb-1",
          agent_id: "agent-1",
          lead_id: null,
          phone_e164: "+919876543210",
          requested_at: "2026-09-08T10:30:00Z",
          status: "scheduled",
          attempts: 0,
          explanation: "Waiting for the time they asked for.",
          last_call_id: null,
          settled_at: null,
          held: false,
          note: "wants the Gachibowli listing",
        },
        {
          id: "cb-2",
          agent_id: "agent-1",
          lead_id: null,
          phone_e164: "+919876543211",
          requested_at: "2026-09-01T10:30:00Z",
          status: "refused",
          attempts: 1,
          explanation: "This number is on the do-not-call list.",
          last_call_id: null,
          settled_at: "2026-09-01T10:31:00Z",
          held: false,
          note: null,
        },
      ],
    },
  },
  {
    // BOTH KINDS OF NUMBER, because they render opposite instructions and a fixture with
    // one of them would sweep half the screen: `supplied_by_us` is the one the client
    // forwards TO, and the other is the connection they hold themselves and must not
    // touch. One of ours is deliberately NOT `answerable` — that branch carries the
    // warning paragraph, which is the only prose on the page a client acts on.
    file: "c/[slug]/phone-number/page.tsx",
    realm: "client",
    element: () => <PhoneNumberPage />,
    routes: {
      "/v1/me": ME,
      // D-1117: the new number's callers step, with an existing number still to move.
      "/v1/new-number": newNumber("callers", {
        e164: "+918047110001",
        forwarded: [{ id: "l1", e164: "+919812345678", reaches_new: false }],
      }),
      "/v1/forwarding": {
        ...WITH_LINE,
        whyb_numbers: [{ id: "new-1", e164: "+918047110001", answering: true }],
      },
      "/v1/call-lines": { call_lines: 2, in_progress: 1, on_trial: false },
      "/v1/forwarding/save-number": { enabled: true },
      "/v1/campaigns/numbers": [
        {
          id: "num-1",
          e164: "+918041234567",
          series: "standard",
          dlt_status: "pending",
          supplied_by_us: true,
          answerable: true,
        },
        {
          id: "num-2",
          e164: "+918041234568",
          series: "standard",
          dlt_status: "pending",
          supplied_by_us: true,
          answerable: false,
        },
        {
          id: "num-3",
          e164: "+911600000001",
          series: "160",
          dlt_status: "registered",
          supplied_by_us: false,
          answerable: true,
        },
      ],
      "/v1/agents": [AGENT],
      "/v1/compliance/kyc": {
        recorded: false,
        is_verified: false,
        number_purchase_available: false,
        status: "not_started",
      },
      "/v1/billing/wallet": { prepaid: true, balance_inr: "2500.00" },
      // Not a deployment that rents numbers in the client's own account (D-693), so the one
      // "not on sale here" line renders; `ownNumbers.test.tsx` sweeps the journey.
      [OWN_NUMBERS_STATUS_PATH]: OWN_NUMBERS_OFF,
    },
  },
  {
    file: "c/[slug]/knowledge/page.tsx",
    realm: "client",
    element: () => <KnowledgePage />,
    routes: {
      "/v1/me": ME,
      "/v1/agents": [AGENT],
      // The owner's staff-curation switch (D-487). Without it `StaffCurationSwitch`
      // renders its ProblemNotice and the scan would cover an error panel.
      "/v1/kb/staff-curation": { staff_may_curate_knowledge: false },
      "/v1/kb/knows": { facts: [], facts_state: "none", items: [], pinned_not_yet_on: [] },
      "/v1/teach/questions": { items: [], open_count: 0 },
      "/v1/kb/teach/open": { teaching: null },
      // What it offers and a common question, from the business profile (D-968), so the
      // sweep covers their rows and the add choice.
      "/v1/business-profile": businessProfileFixture({ faqs: [{ question: "Do you take UPI?", answer: "Yes." }] }),
      // Documents and web pages (D-534). One row per state family, so the sweep covers
      // the populated list rather than its empty state: a live PDF, and a photograph
      // waiting for the client to confirm what was read off it.
      "/v1/kb/uploads": [
        {
          id: "0192f0aa-7777-7000-8000-000000000001",
          source_id: "0192f0aa-8888-7000-8000-000000000001",
          name: "Price list.pdf",
          source_kind: "pdf",
          ingest_status: "processed",
          ingest_detail: null,
          review_state: "approved",
          is_live: true,
          version: 1,
          filename: "Price list.pdf",
          byte_size: 284_912,
          source_url: null,
          text_provenance: null,
          change_detected_at: null,
        },
        {
          id: "0192f0aa-7777-7000-8000-000000000002",
          source_id: "0192f0aa-8888-7000-8000-000000000002",
          name: "Rates board",
          source_kind: "image",
          ingest_status: "received",
          ingest_detail: null,
          review_state: "pending_approval",
          is_live: false,
          version: 1,
          filename: "rates.jpg",
          byte_size: 1_204_112,
          source_url: null,
          text_provenance: "ocr",
          change_detected_at: null,
        },
      ],
      // One note in use and one removed, so the rename, remove and put-back controls
      // are all on the swept screen.
      "/v1/kb/notes": {
        notes: [
          {
            id: "kb-1",
            name: "Clinic timings",
            state: "in_use",
            version: 2,
            chunks: 3,
            changed_at: "2026-08-10T06:00:00Z",
            restorable: true,
          },
          {
            id: "kb-2",
            name: "Diwali hours",
            state: "removed",
            version: 1,
            chunks: 1,
            changed_at: "2026-08-12T06:00:00Z",
            restorable: true,
          },
        ],
      },
    },
  },
  {
    file: "c/[slug]/messaging-consent/page.tsx",
    realm: "client",
    element: () => <MessagingConsentPage />,
    routes: { "/v1/me": ME },
  },
  {
    file: "c/[slug]/performance/page.tsx",
    realm: "client",
    element: () => <PerformancePage />,
    routes: {
      "/v1/me": ME,
      // D-944: this week measured in two languages, an earlier week unmeasured.
      "/v1/analytics/reply-speed?weeks=4": REPLY_SPEED_FIXTURE,
      [`/v1/performance?days=30&to=${todayIST()}&test_calls=false`]: {
        days: 30,
        funnel: { calls: 51, connected: 39, qualified: 14 },
        connect_rate_pct: 76,
        qualify_rate_pct: 36,
        inbound: 30,
        outbound: 21,
        avg_duration_s: 154,
        outcomes: { appointment_booked: 14, no_answer: 8, enquiry: 29 },
        busiest_hours_ist: [
          0, 0, 0, 0, 0, 0, 0, 0, 0, 2, 5, 3, 1, 0, 0, 4, 6, 9, 12, 7, 2, 0, 0,
          0,
        ],
      },
      ...performanceAnalytics(),
    },
  },
  {
    file: "c/[slug]/settings/business/page.tsx",
    realm: "client",
    element: () => <BusinessProfilePage />,
    routes: { "/v1/me": ME, "/v1/business-profile": businessProfileFixture(), "/v1/agents": [] },
  },
  {
    file: "c/[slug]/settings/lead-details/page.tsx",
    realm: "client",
    element: () => <LeadDetailsPage />,
    routes: {
      "/v1/me": ME,
      "/v1/lead-fields": LEAD_FIELDS,
      "/v1/inbound-lines/l1/notes": LINE_NOTES,
      "/v1/call-outcomes": {
        max_outcomes: 8,
        agents: [
          {
            id: "a1",
            name: "Front desk",
            direction: "inbound",
            status: "live",
            starting: false,
            draft: "done",
            digest: "o1",
            outcomes: [
              {
                key: "wants_to_buy",
                label: "Wants to buy",
                meaning: "The caller wants to order.",
                counts_when: "The caller names a product and a quantity.",
                not_when: "",
                lead_status: "interested",
              },
            ],
          },
        ],
      } satisfies CallOutcomes,
    },
  },
  {
    // The same facts asked one at a time.
    file: "c/[slug]/settings/business/page.tsx",
    search: "mode=steps",
    realm: "client",
    element: () => <BusinessProfilePage />,
    routes: { "/v1/me": ME, "/v1/business-profile": businessProfileFixture(), "/v1/agents": [] },
  },
  {
    // NOT opted in, and the channel NOT deliverable — the state with the most markup on
    // it: the notice text, the grant control, and the "we cannot send yet" refusal that
    // an opted-in account never renders.
    file: "c/[slug]/settings/alerts/page.tsx",
    realm: "client",
    element: () => <AlertsPage />,
    routes: {
      "/v1/me": ME,
      "/v1/team-alerts/contacts": teamAlertReads()["/v1/team-alerts/contacts"],
      [DAILY_SUMMARY_PATH]: { enabled: false, slot: "evening", email_addresses: 1, whatsapp: true },
      ...ALERTS_PAGE_READS,
      "/v1/compliance/whatsapp-alerts": {
        status: "none",
        channel: null,
        captured_at: null,
        notice_version: null,
        messageable: false,
        current_notice_version: "whatsapp-alerts-v1",
        current_notice_text:
          "I agree that WHYB Voice may send WhatsApp messages to this number to alert me about activity in my own account, such as a hot lead. I can withdraw this at any time from this screen.",
        delivery_available: false,
        delivery_unavailable_reason: "no_credential",
      },
    },
  },
  {
    file: "c/[slug]/settings/models/page.tsx",
    realm: "client",
    element: () => <ClientLlmModelPage params={slug} />,
    routes: {
      "/v1/me": ME,
      "/v1/organization/llm-defaults": clientLlmTiers(),
    },
  },
  {
    file: "c/[slug]/settings/team/page.tsx",
    realm: "client",
    element: () => <TeamPage />,
    routes: {
      "/v1/me": ME,
      "/v1/members": MEMBERS,
      // The owner-only roster behind the email column (round-2 redesign).
      "/v1/team/members": [
        { id: "u1", name: "Priya Nair", email: "priya@example.com", role: "owner", joined_at: "2026-07-01T09:00:00Z" },
        { id: "u2", name: "Kiran Babu", email: "kiran.b@example.com", role: "staff", joined_at: "2026-07-02T09:00:00Z" },
      ],
      "/v1/invitations": [
        {
          id: "inv-1",
          email: "kiran@example.com",
          role: "staff",
          created_at: "2026-08-12T09:00:00Z",
          expires_at: "2026-08-19T09:00:00Z",
        },
      ],
    },
  },
  {
    // CREDITS & BILLING — the hub the four money screens folded into (D-525). Swept on
    // its OVERVIEW tab and in the state that renders the most and is the most dangerous
    // to get wrong: STOPPED (the alert banner), with an unfinished payment above
    // everything, a full drawdown and the "what calls cost" explainer. The other three
    // tabs need a CLICK and this sweep renders rather than drives, so each is swept in
    // the file that drives it — `credits.test.tsx` (the receipt dialog and Transactions),
    // `usage.test.tsx` and `spend.test.tsx` (Usage), `clientInvoice.test.tsx` (the
    // statement).
    file: "c/[slug]/billing/page.tsx",
    realm: "client",
    element: () => <BillingPage params={slug} />,
    routes: {
      // The default Usage view's owner reads, unanswered: this sweep is about the wallet
      // header in its most dangerous state (`billingHub.tsx` explains the defaults).
      ...hubUsageIdle(),
      [COST_PER_RESULT_ROUTE]: COST_PER_RESULT,
      // D-1055: the partner link, not made yet, with no reward published.
      "/v1/billing/partner-link": { code: null, reward_inr: null },
      // The lot queue of a wallet that has run dry: no open lot, no minutes on either quality.
      "/v1/billing/wallet/lots": {
        lots: [],
        overdraft_inr: "0.00",
        tiers: [
          { voice_tier: "clear", label: "Clear", minutes_left: "0" },
          { voice_tier: "studio", label: "Studio", minutes_left: "0" },
        ],
      },
      "/v1/me": ME,
      "/v1/billing/wallet": WALLET_STOPPED,
      "/v1/billing/wallet/ledger?limit=50": WALLET_LEDGER,
      "/v1/billing/wallet/topups": WALLET_ATTEMPTS,
      "/v1/billing/wallet/refunds": [
        { amount_inr: "400.00", requested_at: "2026-10-28T06:30:00Z", reaches_you_within_working_days: 7 },
      ],
      "/v1/billing/topups/capability": {
        online_payments_available: true,
        provider_orders_available: true,
        min_topup_inr: "100.00",
        max_topup_inr: "100000.00",
      },
      "/v1/billing/topups/packs": CREDIT_PACKS,
    },
  },
  {
    // Swept AT THE CEILING, which is the state that renders the most: the warning
    // notice, the offer and the button that opens the money dialog. `within` would
    // render three tiles and nothing axe has an opinion about. The DIALOG itself is
    // swept in `aiQuota.test.tsx`, because opening it needs a click and this sweep
    // renders rather than drives.
    file: "c/[slug]/ai-assist/page.tsx",
    realm: "client",
    element: () => <AiAssistPage />,
    routes: { "/v1/me": ME, "/v1/billing/ai-quota": AI_QUOTA_AT_CEILING },
  },
  {
    // Agreements & readiness. Fixtured in the state with the MOST markup and the most to
    // get wrong: nothing accepted, so the verdict box, the draft notice, four document
    // cards, the acceptance checkbox with its statement, the submit button and a blocker
    // row are all on screen at once. The accepted state renders a strict subset.
    file: "c/[slug]/agreements/page.tsx",
    realm: "client",
    element: () => <AgreementsPage />,
    routes: {
      "/v1/me": ME,
      "/v1/legal/readiness": LEGAL_READINESS,
    },
  },
  {
    file: "c/[slug]/verify-business/page.tsx",
    realm: "client",
    element: () => <VerifyBusinessPage />,
    routes: {
      "/v1/me": ME,
      "/v1/compliance/kyc": KYC_RECORD_D692,
      "/v1/compliance/outbound-pledge": PLEDGE,
      "/v1/compliance/autodialer-notice": CALLING_NUMBERS_DUE,
      // The DLT section. Populated and NOT active, so both status rows and the "what is on
      // file" list render — the state with the most markup in it.
      "/v1/compliance/dlt-registration": {
        recorded: true,
        status: "submitted",
        tm_link_status: "pending",
        pe_id: "1101234567890123456",
        entity_name: "Sri Clinic Pvt Ltd",
        registered_at: "2026-07-01T04:00:00Z",
        verified_at: "2026-08-01T04:00:00Z",
        is_active: false,
      },
      // The phone-numbers step card (D-693), on a deployment that does not show it; its
      // populated states are swept by `ownNumbers.test.tsx`.
      [OWN_NUMBERS_STATUS_PATH]: OWN_NUMBERS_OFF,
    },
  },
  {
    file: "invite/page.tsx",
    realm: "client",
    element: () => <InvitePage />,
    routes: { "/v1/me": ME },
  },
  {
    // Where Google, Zoho and HubSpot return a client after consent (D-700). Opened with no
    // consent in progress it renders its refusal, the state with the most markup.
    file: "oauth/callback/[provider]/page.tsx",
    realm: "client",
    element: () => <OAuthCallbackPage params={Promise.resolve({ provider: "google" })} />,
    routes: { "/v1/me": ME },
  },
  {
    // The junction that turns "I have a session" into "this is my console". It renders a
    // skeleton while `/v1/me` answers and a refusal if it cannot, so both of its states
    // are scannable — and the skeleton is the one that matters here, because a junction
    // that announced nothing would leave a screen-reader user on a silent page while the
    // redirect was decided.
    file: "c/page.tsx",
    realm: "client",
    element: () => <ClientConsoleJunction />,
    routes: { "/v1/me": ME, "/v1/first-run": { due: false }, "/v1/go-live": { due: false }, "/v1/agents": [] },
  },
  {
    file: "signup/page.tsx",
    realm: "client",
    element: () => <SignupPage />,
    routes: { "/v1/me": ME },
  },
  {
    file: "page.tsx",
    realm: "client",
    element: () => <Home />,
    routes: RATE_CARD_ROUTES,
  },
  /*
   * The seven interior marketing pages. Static server components with no data of their
   * own, so each renders its populated state from an empty fixture — which is why they
   * are swept rather than waived: there is nothing here that a browser-mode run would see
   * and jsdom would not, apart from the layout rules axe cannot evaluate anywhere.
   *
   * All seven render the same chrome (`components/marketing/pageShell.tsx`), so the
   * header's navigation, its disclosure menu and the two footer landmarks are scanned
   * eight times over rather than once — which is the coverage the homepage alone could
   * not give, since a duplicated landmark name only shows up when two of them exist.
   */
  {
    file: "solutions/page.tsx",
    realm: "client",
    element: () => <SolutionsPage />,
    routes: {},
  },
  {
    file: "industries/page.tsx",
    realm: "client",
    element: () => <IndustriesPage />,
    routes: {},
  },
  {
    file: "why-whyb-voice/page.tsx",
    realm: "client",
    element: () => <WhyWhybPage />,
    routes: {},
  },
  {
    file: "pricing/page.tsx",
    realm: "client",
    element: () => <PricingPage />,
    routes: RATE_CARD_ROUTES,
  },
  {
    file: "roi/page.tsx",
    realm: "client",
    element: () => <RoiPage />,
    routes: RATE_CARD_ROUTES,
  },
  {
    file: "security/page.tsx",
    realm: "client",
    element: () => <SecurityPage />,
    routes: {},
  },
  {
    file: "resources/page.tsx",
    realm: "client",
    element: () => <ResourcesPage />,
    routes: {},
  },
  // Wave C lane C5 (D-1055, D-1056): the trust page, the sales sheet, the developer docs,
  // the partner programme, the content estate and the held compare pages.
  { file: "(public)/trust/page.tsx", realm: "client", element: () => <TrustPage />, routes: {} },
  {
    file: "(public)/at-a-glance/page.tsx",
    realm: "client",
    element: () => <AtAGlancePage />,
    routes: RATE_CARD_ROUTES,
  },
  { file: "(public)/developers/page.tsx", realm: "client", element: () => <PublicDevelopersPage />, routes: {} },
  {
    file: "partners/page.tsx",
    realm: "client",
    element: () => <PartnersPage />,
    routes: { "/v1/public/partner-terms": { reward_inr: null, min_first_payment_inr: "500.00" } },
  },
  { file: "(public)/telugu/page.tsx", realm: "client", element: () => <TeluguPage />, routes: RATE_CARD_ROUTES },
  {
    file: "(public)/business-types/page.tsx",
    realm: "client",
    element: () => <BusinessTypesPage />,
    routes: RATE_CARD_ROUTES,
  },
  ...(
    [
      ["receptionist", JobReceptionistPage],
      ["missed-call-call-back", JobMissedCallPage],
      ["lead-call", JobLeadCallPage],
      ["campaigns", JobCampaignsPage],
      ["reminders", JobRemindersPage],
    ] as const
  ).map(([slug, Page]) => ({
    file: `(public)/jobs/${slug}/page.tsx`,
    realm: "client" as const,
    element: () => <Page />,
    routes: RATE_CARD_ROUTES,
  })),
  {
    file: "(public)/compare/[slug]/page.tsx",
    realm: "client",
    element: () => <ComparePage params={Promise.resolve({ slug: "calling-software" })} />,
    routes: RATE_CARD_ROUTES,
  },
  // The public legal pages. Swept here so the coverage guard below sees them, and swept
  // AGAIN — over all eight documents rather than this one representative — in
  // tests/legal.test.tsx, because the documents differ in content and only one of them
  // has a five-column table.
  {
    file: "legal/page.tsx",
    realm: "client",
    element: () => <LegalIndexPage />,
    routes: {},
  },
  {
    file: "legal/[slug]/page.tsx",
    realm: "client",
    element: () => (
      <LegalDocumentRoute params={Promise.resolve({ slug: "privacy" })} />
    ),
    routes: {},
  },
];

/** A window mid-drain: the state with the most controls on the screen. */
const MAINTENANCE_WINDOW = {
  id: "0199a0b0-0000-7000-8000-0000000000ff",
  reason: "Upgrading the telephony stack. Nothing is deleted.",
  starts_at: "2026-09-06T20:30:00Z",
  ends_at: "2026-09-06T21:30:00Z",
  state: "draining" as const,
  max_drain_minutes: 15,
  drain_deadline_at: "2026-09-06T20:45:00Z",
  activated_at: null,
  forced: false,
  stragglers: null,
  in_flight: {
    calls: 2,
    jobs: 0,
    tenants_unreached: 0,
    complete: true,
    measured_at: "2026-09-06T20:31:00Z",
  },
  ended_at: null,
  cancelled_at: null,
  announced: true,
};

/** One voice on the hosted voices list (`HostedVoiceOut`), offered and with a preview. */
function hostedVoice(over: Partial<HostedVoice> = {}): HostedVoice {
  return {
    voice_id: "engine:anjali",
    vendor_id: "anjali",
    company: "Sarvam",
    label: "Anjali",
    vendor_label: "Anjali",
    display_label: null,
    gender_tag: null,
    tones: [],
    source: "engine",
    rung: "clear",
    band: "studio",
    sold: true,
    not_sold_reason: null,
    is_custom: false,
    accent: "te",
    accent_label: "Telugu",
    gender: null,
    languages: ["te-IN", "hi-IN", "en-IN"],
    description: "Warm and calm",
    language_note: "Its own language is Telugu. It speaks others with that accent.",
    state: "enabled",
    added: true,
    offered: true,
    synced_at: "2026-10-08T04:30:00Z",
    curated_at: "2026-10-08T05:00:00Z",
    withdrawn_at: null,
    preview_available: true,
    preview_source: "upload",
    used_by: { live: 0, ready: 0, not_published: 0, total: 0 },
    person_clone: false,
    clone_consent: null,
    clone_blocker: null,
    ...over,
  };
}

const ADMIN_SCREENS: Screen[] = [
  {
    // Off, paging by email only, one escalated incident and a ledger row: every notice and
    // list on the screen renders.
    file: "admin/ops/healer/page.tsx",
    realm: "admin",
    element: () => <OpsHealerPage />,
    routes: {
      "/v1/admin/me": {
        ...ADMIN_ME,
        permissions: [...ADMIN_ME.permissions, "ops:manage"],
      },
      "/v1/ops/healer": {
        enabled: false,
        paused: ["outbox_replay"],
        unknown_paused: [],
        playbooks: [
          {
            key: "line_protection",
            title: "Line protection",
            triggers: ["agent_line_broken"],
            woken_by: [
              {
                code: "agent_line_broken",
                title: "An agent's calls are failing",
                meaning: "Most of its recent real calls failed or ended within ten seconds.",
                next_step: "Watch here.",
              },
            ],
            action: "Hold the line and tell the client.",
            verify: "The agent reads back cleanly.",
            undo: "Give the line back.",
            max_attempts: 2,
            cooldown_s: 900,
            blast_radius: "agent",
            job: null,
            automatic: true,
            pausable: true,
            paused: true,
          },
        ],
        paging: {
          whatsapp_available: false,
          whatsapp_reason: "no_provider_configured",
          whatsapp_enabled: false,
          founder_number_set: false,
          founder_number_from_console: false,
          email_set: true,
        },
        open_incidents: 1,
        escalated_incidents: 1,
        waiting_incidents: 1,
        shadow: ["voice_fallback"],
        metrics: { days: 7, actions: 4, failed: 1, undone: 0, shadow: 1, recurrences: 0 },
      },
      "/v1/ops/healer/incidents?open_only=true&limit=51": {
        items: [
          {
            id: "019f1000-0000-7000-8000-0000000000i1",
            playbook: "line_protection",
            trigger_code: "agent_line_broken",
            scope: "agent",
            tenant_id: "019f1000-0000-7000-8000-0000000000t1",
            agent_id: "019f1000-0000-7000-8000-0000000000a1",
            state: "escalated",
            attempts: 2,
            next_attempt_at: null,
            component: null,
            public: false,
            public_title: null,
            last_outcome: "held_for_person",
            opened_at: "2026-10-09T04:00:00Z",
            mitigated_at: "2026-10-09T04:01:00Z",
            escalated_at: "2026-10-09T06:00:00Z",
            resolved_at: null,
            kind: {
              code: "agent_line_broken",
              title: "An agent's calls are failing",
              meaning: "Most of its recent real calls failed or ended within ten seconds.",
              next_step: "Watch here.",
            },
            group: "Line protection",
            automatic: true,
            progress: "Line broke again after it was given back; held until you turn it back on",
            ref: "000000i1",
            bucket: "needs_person",
            problem: "An agent's calls are failing",
            why: "Line broke again after it was given back; held until you turn it back on.",
            client: { id: "019f1000-0000-7000-8000-0000000000t1", name: "Acme", slug: "acme" },
            agent_name: "Anjali",
            place: {
              kind: "campaign",
              id: "019f1000-0000-7000-8000-0000000000d1",
              name: "Visits",
              archived: false,
              script_lines: ["Step 2: Shall I book a visit for you?"],
              more_lines: 1,
            },
            calls: 4,
            last_call_at: "2026-10-09T03:00:00Z",
            seen_count: 1,
            last_seen_at: null,
            action: { kind: "open_agent", label: "Open the agent", target: null },
          },
          {
            id: "019f1000-0000-7000-8000-0000000000i2",
            ref: "000000i2",
            playbook: "outbox_replay",
            trigger_code: "outbox_dead_letter",
            tenant_id: null,
            agent_id: null,
            state: "mitigated",
            public: false,
            opened_at: "2026-10-09T04:00:00Z",
            kind: { code: "outbox_dead_letter", title: "Jobs failed", meaning: "Some jobs failed.", next_step: "Read them." },
            automatic: true,
            bucket: "waiting",
            problem: "Background jobs failed after every retry",
            why: "This repair is switched off in configuration.",
            client: null,
            agent_name: null,
            place: null,
            calls: null,
            last_call_at: null,
            seen_count: 3,
            last_seen_at: "2026-10-09T06:00:00Z",
            action: { kind: "open_setting", label: "Turn the repair on", target: "healer_paused_playbooks" },
          },
        ],
      },
      "/v1/ops/healer/results?limit=50": {
        days: 7,
        counts: { repaired: 1, undone: 0, came_back: 0, closed: 0 },
        items: [
          {
            id: "019f1000-0000-7000-8000-0000000000l1",
            kind: "repaired",
            at: "2026-10-09T04:01:00Z",
            problem: "An agent's calls are failing",
            outcome: "Protected the line, then gave it back working.",
            client: { id: "019f1000-0000-7000-8000-0000000000t1", name: "Acme", slug: "acme" },
            agent_id: "019f1000-0000-7000-8000-0000000000a1",
            agent_name: "Anjali",
            place: null,
            incident_id: "019f1000-0000-7000-8000-0000000000i1",
            postmortem: "The line was held for 40 minutes.",
          },
        ],
        checks: [
          {
            playbook: "number_reconcile",
            title: "Phone number check",
            state: "failed",
            runs: 7,
            failed: 7,
            line: "7 runs, 7 failed",
            last_at: "2026-10-09T04:01:00Z",
            reason: "Phone carrier: Missing the Plivo token.",
            action: { kind: "open_credential", label: "Open Credentials and keys", target: "plivo_auth_token" },
            what: "Checks every number.",
          },
        ],
      },
    },
  },
  {
    file: "admin/layout.tsx",
    realm: "admin",
    element: () => (
      <AdminLayout>
        <p>console body</p>
      </AdminLayout>
    ),
    routes: {
      "/v1/admin/me": ADMIN_ME,
      "/v1/admin/compliance/holds": [HELD_TENANT],
      // A client asking for more lines, so the bell's per-client row is swept.
      "/v1/admin/call-line-requests": [
        { tenant_id: "t1", name: "Acme", lines_at_request: 2, wanted_lines: 4, created_at: "2026-11-05T06:30:00Z" },
      ],
    },
  },
  {
    file: "admin/page.tsx",
    realm: "admin",
    element: () => <AdminClientsPage />,
    routes: {
      "/v1/admin/me": ADMIN_ME,
      // A PAGE, not an array, and a total larger than the rows: the directory is searched
      // and paged server-side, and the pager only renders when there is a page to go to —
      // so a fixture whose total equals its rows would leave those controls unscanned.
      "/v1/admin/tenants": { rows: [TENANT_SUMMARY], total: 90, limit: 25, offset: 0 },
      // One account nobody was invited into, so its notice is swept.
      "/v1/admin/onboarding/unfinished": [
        {
          tenant_id: "t9",
          name: "Leftover Organics",
          slug: "leftover-organics",
          created_at: "2026-10-01T00:00:00Z",
          vertical_template: "custom",
          owner_present: false,
          invite_pending: false,
          steps_done: 0,
          steps_total: 8,
          blockers: ["business_hours_missing"],
          profile_saved_at: null,
        },
      ],
    },
  },
  {
    // The client header and the grouped section menu every client page sits in (D-661).
    file: "admin/tenants/[tenantId]/layout.tsx",
    realm: "admin",
    element: () => (
      <TenantLayout params={tenant}>
        <p>client page body</p>
      </TenantLayout>
    ),
    routes: {
      ...TENANT_ROUTES,
      // `plan_tier` is required on the wire and the header prints it; the shared fixture
      // predates the field. Capped, so the second pill is scanned too.
      "/v1/admin/tenants/t1": { ...TENANT_SUMMARY, plan_tier: "prepaid", capped: true },
    },
  },
  {
    file: "admin/tenants/[tenantId]/readiness/page.tsx",
    realm: "admin",
    element: () => <TenantReadinessPage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      // Blocked, and blocked on BOTH sides, because that is the state with the most
      // markup: two grouped cards, the summary notice and a remedy link.
      "/v1/admin/tenants/t1/readiness": {
        tenant_id: "t1",
        may_operate: false,
        blocked_on_whyb: 1,
        rows: [
          {
            rule: "kyc_missing",
            title: "Identity not verified",
            reason: "This account has no verification on file.",
            actor: "whyb",
            next_step: "Record the verification on the Identity screen.",
          },
          {
            rule: "agreements_not_accepted",
            title: "Agreements not accepted",
            reason: "The account owner has not accepted the agreements.",
            actor: "client",
            next_step: "The owner accepts them on their own readiness screen.",
          },
        ],
      },
    },
  },
  {
    file: "admin/tenants/[tenantId]/activity/page.tsx",
    realm: "admin",
    element: () => <TenantActivityPage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      "/v1/admin/tenants/t1/activity?limit=25&offset=0": {
        tenant_id: "t1",
        total: 90,
        limit: 25,
        offset: 0,
        entries: [
          {
            id: "a1",
            at: "2026-09-19T06:30:00Z",
            action: "admin.plan_tier_changed",
            object_type: "organization",
            object_id: "t1",
            actor_type: "admin",
            actor_id: "u1",
            actor_label: "Ops Anand",
            via_grant_id: null,
          },
          {
            id: "a2",
            at: "2026-09-18T06:30:00Z",
            action: "leads.status_changed",
            object_type: "lead",
            object_id: "l1",
            actor_type: "admin",
            actor_id: "u1",
            actor_label: "Ops Anand",
            // The view-as pill, so axe sees it.
            via_grant_id: "g1",
          },
        ],
      },
    },
  },
  {
    // The view-as start page (D-730), in the state it renders without starting anything:
    // a link that names no client. The working state asks for a code and navigates away.
    file: "admin/view-as/page.tsx",
    realm: "admin",
    element: () => <ViewAsStartPage />,
    search: "slug=",
    routes: {},
  },
  {
    file: "admin/health/page.tsx",
    realm: "admin",
    element: () => <ClientHealthPage />,
    routes: {
      "/v1/admin/client-health": { computed_at: "2026-11-05T04:00:00Z", accounts: [
        {
          tenant_id: "t1",
          name: "Sri Traders",
          slug: "sri-traders",
          plan_tier: "managed",
          status: "active",
          severity: "stop",
          signals: [
            {
              rule: "deliveries_failing",
              severity: "stop",
              causes: [],
              count: 3,
              waiting_on: "whyb",
            },
            // A trial waiting on its agreements, so the neutral pills are scanned too.
            {
              rule: "outbound_waiting_on_client",
              severity: "warn",
              causes: ["agreements_not_accepted"],
              count: null,
              waiting_on: "client",
            },
          ],
          calls_7d: 2,
          calls_prev_7d: 40,
          calls_basis: "measured",
          last_call_at: "2026-08-10T06:30:00Z",
          on_trial: true,
          spend_used_inr: "900.5000",
          spend_cap_inr: "1000.0000",
        },
      ] },
    },
  },
  {
    file: "admin/kyc-reviews/page.tsx",
    realm: "admin",
    element: () => <KycReviewsPage />,
    routes: {
      "/v1/admin/kyc/reviews": [
        {
          tenant_id: "t1",
          name: "Sri Clinic",
          slug: "sri-clinic",
          status: "submitted",
          kyc_path: "manual",
          owner_id_type: "pan",
          digilocker_required: false,
          submitted_at: "2026-02-01T06:00:00Z",
        },
      ],
    },
  },
  {
    // Proof owed, refused and closed, so every pill is swept.
    file: "admin/call-complaints/page.tsx",
    realm: "admin",
    element: () => <CallComplaintsPage />,
    routes: {
      "/v1/admin/me": { ...ADMIN_ME, permissions: ["org:read", "admin:tenants"] },
      "/v1/admin/call-complaints": ["open", "rejected", "accepted"].map((status, i) => ({
        id: `c${i}`,
        tenant_id: "t1",
        tenant_name: "Sri Clinic",
        tenant_slug: "sri-clinic",
        reference_id: `PUCC-2026-99000005${i}`,
        status,
        from_number: "+914049001234",
        to_number: "+919876543210",
        call_id: null,
        call_date: "2026-12-01",
        category: "Received spam call",
        rejection_reason: status === "rejected" ? "Logo missing" : null,
        registered_at: "2026-12-10T08:00:00Z",
        proof_due_at: "2026-12-16T18:30:00Z",
        proof_sent_at: null,
      })),
    },
  },
  {
    // D-1117: a client at each kind of turn, so every pill and every next action is swept.
    file: "admin/new-numbers/page.tsx",
    realm: "admin",
    element: () => <NewNumbersPage />,
    routes: {
      "/v1/admin/me": { ...ADMIN_ME, permissions: ["org:read", "admin:tenants"] },
      "/v1/admin/numbers/accounts": [
        {
          engine: "pipecat",
          label: "our own call loop",
          in_use: false,
          buying_blocked: null,
          answering_blocked: null,
        },
      ],
      "/v1/admin/new-numbers?engine=pipecat": { clients: JOURNEYS, total: JOURNEYS.length },
      "/v1/admin/new-numbers": { clients: JOURNEYS, total: JOURNEYS.length },
    },
  },
  {
    // D-941 amended: one client with a number filed and one still to file, so the form and
    // the alarm notice are both swept.
    file: "admin/calling-numbers/page.tsx",
    realm: "admin",
    element: () => <CallingNumbersPage />,
    routes: {
      "/v1/admin/me": { ...ADMIN_ME, permissions: ["org:read", "admin:tenants"] },
      "/v1/admin/calling-number-filings": CALLING_NUMBER_FILINGS,
    },
  },
  {
    // D-699: the payments page with a mode mismatch and one open dispute, so the warn notice
    // and the dispute actions are both swept.
    file: "admin/payments/page.tsx",
    realm: "admin",
    element: () => <PaymentsPage />,
    routes: {
      "/v1/admin/me": { ...ADMIN_ME, permissions: ["org:read", "admin:tenants"] },
      "/v1/admin/payments/status": {
        provider: "razorpay",
        mode: "live",
        key_id_mode: "test",
        key_id_set: true,
        key_secret_set: true,
        webhook_secret_set: true,
        online_payments_available: false,
        provider_orders_available: false,
        unavailable_reason: "payment_mode_mismatch",
        webhook_path: "/hooks/v1/razorpay",
        subscribed_events: ["payment.captured"],
        alarms: [],
      },
      "/v1/admin/payments/disputes?limit=200&include_closed=false": [
        {
          tenant_id: "t1",
          tenant_name: "Sri Clinic",
          dispute_id: "disp_1",
          payment_id: "pay_1",
          amount_inr: "390.00",
          hold_inr: "390.00",
          status: "open",
          phase: "chargeback",
          reason_code: "chargeback",
          respond_by: "2026-10-20T00:00:00Z",
          action_required: false,
          created_at: "2026-10-09T00:00:00Z",
        },
      ],
    },
  },
  {
    file: "admin/holds/page.tsx",
    realm: "admin",
    element: () => <HeldAccountsPage />,
    routes: { "/v1/admin/compliance/holds": [HELD_TENANT] },
  },
  {
    file: "admin/announcements/page.tsx",
    realm: "admin",
    element: () => <AnnouncementsPage />,
    routes: {
      "/v1/admin/me": { ...ADMIN_ME, permissions: ["admin:tenants"] },
      "/v1/admin/announcements": {
        total: 2,
        items: [
          {
            id: "a1",
            message: "Planned maintenance on Sunday 26 Oct, 02:00 to 03:00 IST. Calls may drop.",
            link_url: "/status",
            link_label: "Status page",
            tone: "warning",
            audience: "all",
            target_tenant_id: null,
            target_tenant_name: null,
            starts_at: "2026-10-24T03:30:00Z",
            ends_at: "2026-10-26T21:30:00Z",
            ended_at: null,
            state: "showing",
            created_at: "2026-10-24T03:00:00Z",
            updated_at: "2026-10-24T03:00:00Z",
          },
          {
            id: "a2",
            message: "Your new number is ready.",
            link_url: null,
            link_label: null,
            tone: "success",
            audience: "tenant",
            target_tenant_id: "t1",
            target_tenant_name: "Sri Traders",
            starts_at: "2026-10-27T03:30:00Z",
            ends_at: null,
            ended_at: null,
            state: "scheduled",
            created_at: "2026-10-24T03:00:00Z",
            updated_at: "2026-10-24T03:00:00Z",
          },
        ],
      },
    },
  },
  {
    file: "admin/assistant/page.tsx",
    realm: "admin",
    element: () => <AdminAssistantPage />,
    routes: {
      "/v1/admin/me": { ...ADMIN_ME, permissions: ["copilot:admin"] },
      "/v1/admin/copilot/conversation?limit=50": { turns: [], has_more: false },
    },
  },
  {
    // The engine switch (D-1097) with the most on it: the engine in use not answering, a
    // paused run with an agent it could not move, one engine ready and one that is not.
    file: "admin/ops/engine/page.tsx",
    realm: "admin",
    element: () => <EngineSwitchPage />,
    routes: {
      "/v1/ops/engine-switch": ENGINE_SWITCH,
      "/v1/ops/engine-switch/numbers": SWITCH_NUMBERS,
    },
  },
  {
    file: "admin/ops/engine/[engine]/page.tsx",
    realm: "admin",
    element: () => <EngineSetupPage params={Promise.resolve({ engine: "pipecat" })} />,
    routes: {
      "/v1/admin/me": {
        ...ADMIN_ME,
        permissions: [...ADMIN_ME.permissions, "platform:config", "platform:secrets"],
      },
      "/v1/ops/engine-switch": ENGINE_SWITCH,
      "/v1/ops/engine-setup/pipecat/voices": SETUP_VOICES,
      "/v1/ops/engine-setup/pipecat/agents": SETUP_AGENTS,
      "/v1/ops/engine-setup/pipecat/left": { working: 0, routes: 2, numbers: 1 },
      "/v1/ops/engine-setup/pipecat/carrier-balance": CARRIER_BALANCE,
      "/v1/ops/config": OPS_CONFIG,
      "/v1/ops/secrets": OPS_SECRETS,
    },
  },
  {
    // PLANNED MAINTENANCE. Swept in the state an operator opens it in most often — a
    // window already DRAINING — because that is the state with the most on the screen:
    // the live counts, the deadline, the amendment form and both stop buttons. An
    // idle-board fixture would sweep the schedule form and none of the controls that
    // matter under pressure.
    file: "admin/ops/maintenance/page.tsx",
    realm: "admin",
    element: () => <MaintenancePage />,
    routes: {
      "/v1/ops/maintenance": {
        current: MAINTENANCE_WINDOW,
        history: [MAINTENANCE_WINDOW],
        notice_lead_hours: 24,
      },
    },
  },
  {
    file: "admin/qa-sampling/page.tsx",
    realm: "admin",
    element: () => <QaSamplingPage />,
    routes: {
      "/v1/admin/qa-samples?status=waiting&order=oldest&limit=50&offset=0": {
        items: [QA_SAMPLE],
        total: 1,
        offset: 0,
        limit: 50,
        waiting_total: 1,
        clients: [
          { tenant_id: QA_SAMPLE.tenant_id, tenant_name: QA_SAMPLE.tenant_name, tenant_slug: QA_SAMPLE.tenant_slug, waiting: 1, sampled: 1 },
        ],
        weeks: [QA_SAMPLE.week_start],
      },
    },
  },
  {
    file: "admin/qa-sampling/[sampleId]/page.tsx",
    realm: "admin",
    element: () => (
      <QaSampleReviewPage params={Promise.resolve({ sampleId: "s1" })} />
    ),
    routes: {
      "/v1/admin/qa-samples/s1": {
        sample: QA_SAMPLE,
        call: {
          ...CALL,
          summary: "Caller booked a Tuesday slot.",
          transcript: [
            {
              idx: 0,
              speaker: "agent",
              text: "Namaskaram, Sri Clinic.",
              lang: "te-IN",
              start_ms: 0,
              redacted: true,
            },
            {
              idx: 1,
              speaker: "caller",
              text: "Call me on [phone ••10].",
              lang: "te-IN",
              start_ms: 2400,
              redacted: true,
            },
          ],
          extraction: {},
          extraction_valid: true,
          unclear_fields: [],
          next_step_by: null,
          goal: null,
          has_recording: false,
          disclosure_played: true,
        },
      },
    },
  },
  {
    file: "admin/new/page.tsx",
    realm: "admin",
    element: () => <NewClientPage />,
    routes: { "/v1/admin/onboarding/unfinished": [] },
  },
  {
    // THREE FIXTURE ROUTES SHORTER THAN IT WAS: the config, credential and key panels
    // moved to `/admin/ops/config` (the founder's correction to D-457), so this screen
    // reads the platform row and nothing else.
    file: "admin/ops/page.tsx",
    realm: "admin",
    element: () => <OpsPage />,
    routes: {
      "/v1/admin/me": ADMIN_ME,
      "/v1/ops/platform": PLATFORM,
      "/v1/ops/vendor-deletions": {
        waiting: [{ task_id: "task-1", tenant_id: "t1", client: "Acme Motors", processor: "voice_engine_manual", holder: "Bolna", scope: "one_person", ask: "Please delete these calls.", vendor_refs: ["exec_one"], status: "open", opened_at: "2026-12-01T06:00:00Z", due_at: "2026-12-31T06:00:00Z", requested_at: null, emailed_to: null, emailed_at: null, email_unconfirmed: false, vendor_reference: null, answered_at: null, note: null }],
        answered: [],
        answered_shown_days: 90,
      },
    },
  },
  {
    // Swept in the ALLOWED costume, which is the opposite choice from `ADMIN_ME` above
    // and is deliberate: the shared fixture holds no real permission at all, so it would
    // render three refusal notices — three `NoticeBox`es inside `Card`s, markup this
    // sweep already covers on a dozen screens — and leave the config form, the credential
    // table and the key-management panel, which is every interactive control on the
    // surface, unscanned. The refused costume is covered by `ops.test.tsx`'s own
    // withheld-panel assertions.
    file: "admin/ops/config/page.tsx",
    realm: "admin",
    element: () => <OpsConfigPage />,
    routes: {
      "/v1/admin/me": {
        ...ADMIN_ME,
        permissions: [
          ...ADMIN_ME.permissions,
          "platform:config",
          "platform:secrets",
        ],
      },
      "/v1/ops/config": OPS_CONFIG,
      "/v1/ops/live-apply?scope=platform&limit=3": { runs: [] },
      // POPULATED, so the twelve-cell rate card renders its TABLE here rather than its
      // "could not read" notice — a scrolling table of rates inside a config screen is
      // markup this sweep has nowhere else to see (D-547).
      "/v1/ops/rate-card": OPS_RATE_CARD,
      "/v1/ops/fx-rate": OPS_FX_RATE,
      "/v1/admin/number-pricing": {
        attested: true,
        inr_per_month: "499.00",
        source: "carrier order form, 1 Oct 2026",
        attested_at: "2026-10-01T06:30:00Z",
      },
      "/v1/ops/tts-prices/plan-fees": { month: "2026-10", as_of: "2026-10-02T06:30:00Z", fees: [{ provider: "cartesia", tier_label: "Studio", reference_plan_inr: "440.00", attested: null }] },
      "/v1/ops/model-prices": OPS_MODEL_PRICES,
      "/v1/ops/inr-llm-prices": OPS_INR_LLM_PRICES,
      // The per-minute rate panel (D-678), with one rate unattested so its warning is scanned.
      "/v1/ops/engine-minute-prices": {
        as_of: "2026-10-02T06:30:00Z",
        prices: [
          { engine: "bolna", rate_key: "byok_llm_voice", inr_per_min: null, effective_from: null, attested_at: null, source_note: null, billable: false, billed_in_seconds: 30, sold_as: "Studio", topup_fee_percent: "0", inr_per_min_with_fee: null, published_parts: [], published_total_inr: null },
          { engine: "bolna", rate_key: "studio", inr_per_min: "2.000000", effective_from: "2026-10-01T00:00:00Z", attested_at: "2026-10-01T00:00:00Z", source_note: "Bolna and Plivo invoices, Oct 2026", billable: true, billed_in_seconds: 30, sold_as: "Clear", topup_fee_percent: "0", inr_per_min_with_fee: null, published_parts: [], published_total_inr: null },
        ],
        costs: [
          { subject: "razorpay_topup_fee", label: "Razorpay fee on a client's top-up", unit: "percent", value: null, effective_from: null, attested_at: null, source_note: null },
        ],
      },
      "/v1/ops/dashboard-data-use": OPS_DASHBOARD_DATA_USE,
      "/v1/ops/in-call-data-use": OPS_IN_CALL_DATA_USE,
      "/v1/ops/secrets": OPS_SECRETS,
      "/v1/ops/secrets/kek": OPS_KEK,
    },
  },
  {
    // Populated with TWO entries whose `source` differs, because the row renders the
    // source in the operator's words and the release confirmation quotes it back — a
    // one-source fixture would leave half of both strings unscanned.
    file: "admin/ops/dnc/page.tsx",
    realm: "admin",
    element: () => <GlobalDncPage />,
    routes: {
      "/v1/admin/me": ADMIN_ME,
      "/v1/ops/dnc/global?limit=500": [
        {
          id: "0192f0aa-7777-7000-8000-000000000001",
          phone_e164: "+919876543210",
          scope: "global",
          source: "regulator",
          added_at: "2026-08-12T09:00:00Z",
          removable: false,
        },
        {
          id: "0192f0aa-7777-7000-8000-000000000002",
          phone_e164: "+919812347788",
          scope: "global",
          source: "platform_block",
          added_at: "2026-08-11T09:00:00Z",
          removable: false,
        },
      ],
    },
  },
  {
    // EVERY ROW SHAPE AND EVERY BANNER, because each is different markup and the ones
    // that matter are the unhappy ones: a `page` still happening that NEVER MAILED (the
    // red banner above the table plus the "not sent" cell — the two pieces of this screen
    // that exist for the founder's worst case), an `attention` that is open and correctly
    // un-mailed, and a `record` that has CLEARED (the "stopped" line and the cleared-at
    // stamp, which no open row renders). `complete: false` also paints the truncation
    // sentence in the window tile, a different element from the empty state.
    file: "admin/ops/alerts/page.tsx",
    realm: "admin",
    element: () => <OpsAlertsPage />,
    routes: {
      // `ops:manage`, for `admin/ops/engine-latency`'s reason: this screen withholds its
      // whole board from a session the server has refused, so the shared fixture would
      // sweep one sentence and none of the markup this entry exists for.
      "/v1/admin/me": {
        ...ADMIN_ME,
        permissions: [...ADMIN_ME.permissions, "ops:manage"],
      },
      "/v1/ops/alerts?days=7": {
        window_days: 7,
        complete: false,
        open_by_severity: { page: 1, attention: 1 },
        open_unmailed_pages: 1,
        episodes: [
          {
            id: "019f0000-0000-7000-8000-000000000001",
            code: "razorpay_money_unapplied",
            stage: "ROUTE_HANDLER",
            severity: "page",
            service: "api",
            detail: "capture event verified and could not be applied",
            ids: { tenant_id: "019f-abc", event_id: "019f-evt" },
            first_seen_at: "2026-09-11T03:12:00Z",
            last_seen_at: "2026-09-11T04:40:00Z",
            occurrences: 4,
            emailed: false,
            emailed_at: null,
            cleared_at: null,
          },
          {
            id: "019f0000-0000-7000-8000-000000000002",
            code: "fx_rate_stale",
            stage: "CORE_LOGIC",
            severity: "attention",
            service: "workers",
            detail: "every published source is older than five days",
            ids: {},
            first_seen_at: "2026-09-10T19:04:00Z",
            last_seen_at: "2026-09-11T04:52:00Z",
            occurrences: 2140,
            emailed: false,
            emailed_at: null,
            cleared_at: null,
          },
          {
            id: "019f0000-0000-7000-8000-000000000003",
            code: "signal_received",
            stage: "PROCESS_RESTART",
            severity: "record",
            service: "voice-runtime",
            detail: "SIGTERM",
            ids: {},
            first_seen_at: "2026-09-11T02:00:00Z",
            last_seen_at: "2026-09-11T02:00:00Z",
            occurrences: 4,
            emailed: false,
            emailed_at: null,
            cleared_at: "2026-09-11T03:00:00Z",
          },
        ],
      },
    },
  },
  {
    // Every breakdown populated, a call over target, a withheld slow figure (below ten
    // calls) beside a present one, and a slowest call with both problem notes, so every
    // painting of the figure and problem cells is swept.
    file: "admin/ops/reply-times/page.tsx",
    realm: "admin",
    element: () => <ReplyTimesPage />,
    routes: {
      "/v1/admin/me": {
        ...ADMIN_ME,
        permissions: [...ADMIN_ME.permissions, "ops:manage"],
      },
      "/v1/ops/reply-times?days=7": replyTimeReport(),
    },
  },
  {
    // D-944: the fleet by language, this week measured, the public page off.
    file: "admin/ops/reply-speed/page.tsx",
    realm: "admin",
    element: () => <ReplySpeedPage />,
    routes: {
      "/v1/admin/me": {
        ...ADMIN_ME,
        permissions: [...ADMIN_ME.permissions, "ops:manage"],
      },
      "/v1/ops/reply-speed-by-language?weeks=4": {
        ...REPLY_SPEED_FIXTURE,
        clients: 3,
        complete: true,
        public_page_enabled: false,
      },
    },
  },
  {
    // D-937: a low area with an example answer, a healthy one, refusals and reasons.
    file: "admin/ops/pip-quality/page.tsx",
    realm: "admin",
    element: () => <PipQualityPage />,
    routes: {
      "/v1/admin/me": {
        ...ADMIN_ME,
        permissions: [...ADMIN_ME.permissions, "ops:manage"],
      },
      "/v1/ops/copilot-quality?days=7&realm=client": pipQualityReport(),
    },
  },
  {
    // D-949: one kind in each state, with and without a note.
    file: "admin/ops/call-mistakes/page.tsx",
    realm: "admin",
    element: () => <CallMistakesPage />,
    routes: {
      "/v1/admin/me": {
        ...ADMIN_ME,
        permissions: [...ADMIN_ME.permissions, "ops:manage"],
      },
      "/v1/ops/call-mistakes": {
        window_days: 30,
        engine: "pipecat",
        engine_label: "Our own call loop",
        checked_calls: 40,
        first_call_at: "2026-08-10T04:30:00Z",
        last_call_at: "2026-08-13T04:30:00Z",
        enough_calls: 20,
        items: [
          { kind: "said_again", label: "Said the same line again", state: "back", instead: "Say each thing once.", accounts: 1, clean_calls: 2, drafts: 1, drafts_waiting: 1, agent_rules: 0, agent_rules_out: 0, rule: "HOW TO SPEAK", calls: 6, per_100_calls: 15, stopped: 3, last_seen_at: "2026-08-13T04:30:00Z", example: { call_id: "call-9", client_slug: "acme", started_at: "2026-08-13T04:30:00Z", turn_idx: 8 }, earlier_calls: 2, earlier_example: { call_id: "call-9", client_slug: "acme", started_at: "2026-08-13T04:30:00Z", turn_idx: 8 }, fixed_in: "agent", item_opened_at: "2026-08-13T04:47:00Z", note: "Rephrase rule added.", noted_at: "2026-08-10T04:30:00Z", noted_by: null },
          { kind: "wrong_language", label: "Answered in a different language from the caller", state: "reaching", instead: "Say each thing once.", accounts: 1, clean_calls: 2, drafts: 1, drafts_waiting: 1, agent_rules: 0, agent_rules_out: 0, rule: "HOW TO SPEAK", calls: 1, per_100_calls: 2.5, stopped: 0, last_seen_at: "2026-08-12T04:30:00Z", example: { call_id: "call-9", client_slug: "acme", started_at: "2026-08-13T04:30:00Z", turn_idx: 8 }, earlier_calls: 0, earlier_example: null, fixed_in: "script", item_opened_at: null, note: null, noted_at: null, noted_by: null },
          { kind: "brackets", label: "Read out something in brackets", state: "stopped", instead: "Say each thing once.", accounts: 1, clean_calls: 2, drafts: 1, drafts_waiting: 1, agent_rules: 0, agent_rules_out: 0, rule: "HOW TO SPEAK", calls: 0, per_100_calls: 0, stopped: 12, last_seen_at: null, example: null, earlier_calls: 0, earlier_example: null, fixed_in: "script", item_opened_at: null, note: null, noted_at: null, noted_by: null },
          { kind: "opened_again", label: "Greeted the caller again in the middle of the call", state: "quiet", instead: "Say each thing once.", accounts: 1, clean_calls: 2, drafts: 1, drafts_waiting: 1, agent_rules: 0, agent_rules_out: 0, rule: "HOW TO SPEAK", calls: 0, per_100_calls: 0, stopped: 0, last_seen_at: null, example: null, earlier_calls: 0, earlier_example: null, fixed_in: "script", item_opened_at: null, note: null, noted_at: null, noted_by: null },
          { kind: "too_long", label: "Said too much in one turn", state: "no_calls", instead: "Say each thing once.", accounts: 1, clean_calls: 2, drafts: 1, drafts_waiting: 1, agent_rules: 0, agent_rules_out: 0, rule: "HOW TO SPEAK", calls: 0, per_100_calls: 0, stopped: 0, last_seen_at: null, example: null, earlier_calls: 16, earlier_example: { call_id: "call-9", client_slug: "acme", started_at: "2026-08-13T04:30:00Z", turn_idx: 8 }, fixed_in: "script", item_opened_at: null, note: null, noted_at: null, noted_by: null },
          { kind: "stalled", label: "Stopped after a few words and left the caller to lead", state: "never_seen", instead: "Say each thing once.", accounts: 1, clean_calls: 2, drafts: 1, drafts_waiting: 1, agent_rules: 0, agent_rules_out: 0, rule: "HOW TO SPEAK", calls: 0, per_100_calls: 0, stopped: 0, last_seen_at: null, example: null, earlier_calls: 0, earlier_example: null, fixed_in: "script", item_opened_at: null, note: null, noted_at: null, noted_by: null },
        ],
      },
      "/v1/ops/call-mistakes/speech-heals?limit=101": { window_days: 30, items: [] },
      "/v1/ops/call-mistakes/fixes?limit=101": {
        window_days: 30,
        items: [
          { id: "01a1a188-0000-7000-8000-000000000001", client_slug: "acme", agent_id: "01a1a188-0000-7000-8000-000000000002", agent_name: "Asha", kind: "said_again", label: "Said the same line again", state: "live", ended_because: null, attempts: 1, version_before: 3, version_after: 4, live_at: "2026-08-13T05:00:00Z", settled_at: null, created_at: "2026-08-13T04:40:00Z", found_by: "call", times: 2, first_opened_at: "2026-08-11T04:40:00Z", still_heard: true },
          { id: "01a1a188-0000-7000-8000-000000000003", client_slug: "acme", agent_id: "01a1a188-0000-7000-8000-000000000002", agent_name: "Asha", kind: "wrong_language", label: "Answered in a different language from the caller", state: "rolled_back", ended_because: "came_back", attempts: 1, version_before: 4, version_after: 5, live_at: "2026-08-12T05:00:00Z", settled_at: "2026-08-12T09:00:00Z", created_at: "2026-08-12T04:40:00Z", found_by: "script_check", times: 1, first_opened_at: "2026-08-12T04:40:00Z", still_heard: false },
        ],
      },
    },
  },
  {
    // The living kit: every shared component in its resting state, with no server reads,
    // so the sweep checks the kit itself rather than a screen's data.
    file: "admin/ops/kit/page.tsx",
    realm: "admin",
    element: () => <KitPage />,
    routes: { "/v1/admin/me": ADMIN_ME },
  },
  {
    // Clients' WhatsApp (D-784): a configured app, a week partly used, one connected client.
    file: "admin/ops/whatsapp/page.tsx",
    realm: "admin",
    element: () => <WhatsAppAdminPage />,
    routes: {
      "/v1/admin/me": {
        ...ADMIN_ME,
        permissions: [...ADMIN_ME.permissions, "admin:tenants"],
      },
      "/v1/admin/whatsapp": ADMIN_WHATSAPP,
    },
  },
  {
    // Ops > How agents speak (D-1137): the languages, and the four folds with an entry of every
    // kind and status, a line of each source and a list of each shape inside them.
    file: "admin/ops/how-agents-speak/page.tsx",
    realm: "admin",
    element: () => <HowAgentsSpeakPage />,
    routes: {
      "/v1/admin/me": {
        ...ADMIN_ME,
        permissions: [...ADMIN_ME.permissions, "ops:manage"],
      },
      "/v1/ops/spoken-style": STYLE_LIST,
      "/v1/ops/spoken-style/te-IN": TELUGU_STYLE,
      "/v1/ops/voice-lines": VOICE_LINES,
      "/v1/ops/call-words": CALL_WORDS,
    },
  },
  {
    // The language review: one item with its counts, both helps, and every action.
    file: "admin/ops/how-agents-speak/review/[language]/page.tsx",
    realm: "admin",
    element: () => <ReviewScreen language="te-IN" />,
    routes: {
      "/v1/admin/me": {
        ...ADMIN_ME,
        permissions: [...ADMIN_ME.permissions, "ops:manage"],
      },
      "/v1/ops/spoken-style/te-IN": TELUGU_STYLE,
      "/v1/ops/speaking/te-IN/review": TELUGU_REVIEW,
    },
  },
  {
    // Ops > Voice comparison (D-946): the set-up, the new-round form with both providers'
    // voice lists and the sentences, and the rounds list.
    file: "admin/ops/voice-comparison/page.tsx",
    realm: "admin",
    element: () => <VoiceComparisonPage />,
    routes: {
      "/v1/admin/me": {
        ...ADMIN_ME,
        permissions: [...ADMIN_ME.permissions, "ops:manage"],
      },
      "/v1/ops/voice-comparison/setup": COMPARISON_SETUP,
      "/v1/ops/voice-comparison/voices": COMPARISON_VOICES,
      "/v1/ops/voice-comparison/sentences?language=te-IN": COMPARISON_SENTENCES,
      "/v1/ops/voice-comparison/rounds": COMPARISON_ROUNDS,
    },
  },
  {
    // The hosted voices screen (D-687) with the row shapes that render different markup: an
    // offered stock voice with a preview, a disabled custom clone with live agents on it,
    // and a Studio voice with no preview clip.
    file: "admin/ops/voices/page.tsx",
    realm: "admin",
    element: () => <VoicesPage />,
    routes: {
      // `ops:manage`: without it the screen withholds itself and the sweep would scan one
      // refusal sentence.
      "/v1/admin/me": {
        ...ADMIN_ME,
        permissions: [...ADMIN_ME.permissions, "ops:manage"],
      },
      "/v1/ops/voices/hosted?scope=added": {
        available: true,
        scope: "added",
        voices: [
          hostedVoice(),
          hostedVoice({
            voice_id: "engine:clone-ravi",
            vendor_id: "clone-ravi",
            label: "Ravi",
            vendor_label: "Ravi",
            is_custom: true,
            state: "disabled",
            offered: false,
            preview_available: false,
            preview_source: null,
            used_by: { live: 2, ready: 0, not_published: 0, total: 2 },
          }),
          hostedVoice({
            voice_id: "byok:meera",
            vendor_id: "meera",
            label: "Meera",
            vendor_label: "Meera",
            source: "byok",
            rung: "studio",
            band: null,
            preview_available: false,
            preview_source: null,
          }),
        ],
        cached: 37,
        offered: 2,
        studio_ready: false,
        note: "2 voices are offered to clients.",
      },
      "/v1/ops/voices/gnani-voices": {
        enabled: false,
        ready: false,
        key_saved: false,
        price_inr_per_kchar: null,
        published_inr_per_kchar: "1.80",
        published_read_on: "2026-12-19",
        published_source: "https://docs.gnani.ai/resources/limits-and-billing",
        minutes_attested: false,
        voices_on: 0,
        disclosed: false,
        missing: ["Save the Gnani API key."],
        live_calls: 0,
        places: 18,
        can_test: true,
        test_accounts: [{ tenant_id: "0192f0aa-1111-7000-8000-000000000001", name: "Sri Stores" }],
        agents_to_change: [],
      },
      "/v1/ops/voices/studio-voices": {
        ready: false,
        cartesia_key_configured: true,
        minute_attested: true,
        synthesis_priced: true,
        voices_listed: false,
        missing: ["Refresh the voices to list the Studio voices."],
        live_studio_agents: 0,
        explanation: "Studio voices are our voice key.",
        note: "Not ready: Refresh the voices to list the Studio voices.",
        key: {
          enabled: false,
          scope: null,
          complete: false,
          using: "none",
          voice_provider: null,
          speaks_on_own_voice: false,
        },
      },
    },
  },
  {
    // TWO accounts, and the fixture's shape is the point of the entry. One is the SIGNED-IN
    // super admin, whose row renders the lockout sentence where its controls would be, and
    // one is a normal admin who has never followed their setup link — so the tier badge,
    // the "setup link outstanding" pill, the three row buttons and the self-refusal are all
    // in the tree at once. A one-row fixture would sweep the list and none of them.
    file: "admin/operators/page.tsx",
    realm: "admin",
    element: () => <OperatorsPage />,
    routes: {
      // `admin:operators`, not the shared ADMIN_ME: every route this screen calls carries
      // it, and without it the screen WITHHOLDS itself — the sweep would scan one refusal
      // panel and none of the markup this entry exists for. The refused costume has its
      // own test in adminOperators.test.tsx.
      "/v1/admin/me": {
        ...ADMIN_ME,
        user_id: "0192f0aa-7777-7000-8000-0000000000a1",
        permissions: [...ADMIN_ME.permissions, "admin:operators"],
      },
      "/v1/admin/operators": {
        operators: [
          {
            id: "0192f0aa-7777-7000-8000-0000000000a1",
            email: "founder@whybvoice.com",
            name: "Sri J",
            role: "superadmin",
            created_at: "2026-07-01T04:30:00Z",
            activated: true,
          },
          {
            id: "0192f0aa-7777-7000-8000-0000000000a2",
            email: "asha@whybvoice.com",
            name: "Asha Rao",
            role: "operator",
            created_at: "2026-08-14T09:15:00Z",
            activated: false,
          },
        ],
      },
    },
  },
  {
    file: "admin/tenants/[tenantId]/page.tsx",
    realm: "admin",
    element: () => <TenantDetailPage params={tenant} />,
    routes: TENANT_ROUTES,
  },
  {
    // The Campaign setup panel moved off the Overview to its own Compliance route (D-661).
    // TENANT_ROUTES already carries the numbers, templates and registration reads it makes.
    file: "admin/tenants/[tenantId]/campaign-setup/page.tsx",
    realm: "admin",
    element: () => <TenantCampaignSetupPage params={tenant} />,
    routes: TENANT_ROUTES,
  },
  {
    // A live campaign and a draft, so the Archive and Delete actions are both swept.
    file: "admin/tenants/[tenantId]/campaigns/page.tsx",
    realm: "admin",
    element: () => <TenantCampaignsPage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      "/v1/campaigns/page?limit=100": {
        items: [
          {
            id: "c-draft",
            name: "Draft list",
            classification: "service",
            status: "draft",
            contacts: 3,
            connected: 0,
            launched_at: null,
            created_at: "2026-11-01T04:00:00Z",
          },
          {
            id: "c-live",
            name: "Renewals",
            classification: "service",
            status: "running",
            contacts: 10,
            connected: 4,
            launched_at: "2026-11-01T05:00:00Z",
            created_at: "2026-11-01T04:00:00Z",
          },
        ],
        total: 2,
        status_counts: {},
        archived_total: 0,
      },
    },
  },
  {
    // Populated with a priced agreement AND a history row: the form, the "in effect"
    // definition list and the history table are three different pieces of markup, and
    // an unpriced fixture would scan none of them.
    file: "admin/tenants/[tenantId]/commercials/page.tsx",
    realm: "admin",
    element: () => <CommercialsPage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      "/v1/admin/tenants/t1/platform-fee": noReply(),
      "/v1/admin/tenants/t1/commercial-terms": {
        tenant_id: "t1",
        state: "set",
        in_effect: PLAN_ROW,
        history: [PLAN_ROW],
        loosening_confirmation: "raise_spend_ceiling:t1",
      },
    },
  },
  {
    // A wallet that is LOW and has both a credit and a debit on it: the low-balance
    // notice, both movement signs and the ledger table are four separate pieces of
    // markup, and a fresh, empty, healthy wallet would scan none of them. All three
    // forms' inputs render on every branch of a successful read, and one entry is left
    // FULLY corrected so the correction panel's select renders with an option missing
    // rather than with everything on the ledger. `payments` is the SAME wallet grouped
    // by bank transfer (D-89) and is what the restatement panel and the payments table
    // render from — a page-level fixture without it renders neither.
    file: "admin/tenants/[tenantId]/numbers/page.tsx",
    realm: "admin",
    element: () => <TenantNumbersPage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      ...callLinesRoute("t1"),
      // The client's existing number with every finding, quiet, and the message on (D-746).
      "/v1/admin/forwarding/tenants/t1?limit=5": ADMIN_FORWARDING,
      // One number we bought and one the client brought that has NO vendor handle: the
      // second is what renders the "link and route" input, which is the only form on the
      // page and therefore the only thing with a label for axe to judge.
      "/v1/admin/numbers/accounts": [],
      "/v1/admin/numbers/tenants/t1": [
        {
          id: "num-1",
          e164: "+918041234567",
          series: "standard",
          dlt_status: "pending",
          provider: "plivo",
          engine_owned: true,
          engine_linked: true,
          monthly_rental_usd: "5.0000",
          released: false,
        },
        {
          id: "num-2",
          e164: "+911600000001",
          series: "160",
          dlt_status: "registered",
          provider: "exotel",
          engine_owned: false,
          engine_linked: false,
          monthly_rental_usd: null,
          released: false,
        },
      ],
    },
  },
  {
    file: "admin/tenants/[tenantId]/credits/page.tsx",
    realm: "admin",
    element: () => <TenantCreditsPage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      "/v1/admin/tenants/t1/credits?limit=50": {
        tenant_id: "t1",
        balance_inr: "150.00",
        is_low: true,
        low_balance_threshold_inr: "200.00",
        entries: [
          {
            id: "0192f0aa-5555-7000-8000-000000000002",
            delta_inr: "-2350.00",
            reason: "usage",
            ref: "0192f0aa-5555-7000-8000-0000000000c9",
            balance_after_inr: "150.00",
            occurred_at: "2026-08-13T05:30:00Z",
            reversible_inr: "0.00",
          },
          {
            id: "0192f0aa-5555-7000-8000-000000000001",
            delta_inr: "2500.00",
            reason: "topup",
            ref: "UTR-902311",
            balance_after_inr: "2500.00",
            occurred_at: "2026-08-12T05:30:00Z",
            reversible_inr: "2500.00",
          },
        ],
        payments: [
          {
            payment_ref: "UTR-902311",
            credited_inr: "2500.00",
            refundable_inr: "2500.00",
            entries: 1,
            first_at: "2026-08-12T05:30:00Z",
          },
        ],
        // ONE OPEN LOT AND A PACK LADDER (D-547), because that is the state that renders
        // the most markup on this screen: the lot list, and the whole re-pricing form with
        // its two selects, its reason field and its type-to-confirm box. An empty wallet
        // renders an empty state and none of it.
        lots: [
          {
            lot_id: "0192f0aa-5555-7000-8000-0000000000e1",
            source: "topup",
            pack_id: "starter",
            override_of_pack_id: null,
            credits_total: "2500.00",
            credits_remaining: "150.00",
            clear_inr_per_min: "5.0000",
            studio_inr_per_min: "8.0000",
            clear_label: "Clear",
            studio_label: "Studio",
            opened_at: "2026-08-12T05:30:00Z",
            closed_at: null,
          },
        ],
        override_packs: [
          {
            pack_id: "pro",
            amount_inr: "25000.00",
            clear_inr_per_min: "4.6000",
            studio_inr_per_min: "6.2500",
          },
        ],
      },
      // A RUNNING TRIAL (D-577), because that is the arm of the trial control that
      // renders the most markup: the facts panel with the cost-to-us line AND the end
      // form with its select, its reason box and its consequence panel. A `null` read
      // renders one sentence and the start form.
      "/v1/admin/tenants/t1/paid": {
        tenant_id: "t1",
        paid: false,
        paid_at: null,
        via: null,
        reason: null,
        trial: "running",
      },
      "/v1/admin/tenants/t1/trial": {
        tenant_id: "t1",
        trial_id: "0192f0aa-5555-7000-8000-0000000000f1",
        status: "active",
        active: true,
        days: 14,
        started_at: "2026-09-01T05:30:00Z",
        ends_at: "2026-09-15T05:30:00Z",
        days_remaining: 5,
        ended_at: null,
        ended_reason: null,
        erase_after: "2026-10-15T05:30:00Z",
        erasure_filed_at: null,
        started_by: null,
        cost_to_us_inr: "1284.50",
      },
    },
  },
  {
    // Swept ACTIVE, the state with the most markup since the erasure panel moved to the
    // Closing screen: the Suspend form with its consequence, reason box and submit. A
    // closed account renders one notice with a link out.
    file: "admin/tenants/[tenantId]/lifecycle/page.tsx",
    realm: "admin",
    element: () => <LifecyclePage params={tenant} />,
    routes: TENANT_ROUTES,
  },
  {
    // A CLOSED account, on purpose: it renders the deadline description list, the
    // countdown, the "their number still rings" disclosure, the reopen control and the
    // erasure form (moved here from Account state) — the heaviest of this screen's shapes. ⚠ The OPEN shape (reason textarea, typed
    // confirmation, danger submit) is NOT scanned here, because this table is keyed by
    // file and takes one entry per screen; every control it uses is a shared primitive
    // swept elsewhere (`TypedConfirmation`, `FIELD`, `DANGER_BUTTON`), and its behaviour
    // is driven in tests/adminAccountManagement.test.tsx.
    file: "admin/tenants/[tenantId]/closure/page.tsx",
    realm: "admin",
    element: () => <TenantClosurePage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      "/v1/admin/tenants/t1/closure": CLOSED_ACCOUNT,
      "/v1/admin/tenants/t1/erasure": [],
    },
  },
  {
    // THREE members on purpose, because each renders a branch the other two do not: an
    // owner (the role the last-owner refusal is written about), a staff member carrying
    // leads (the sentence that decides a removal), and one who is deactivated and whose
    // address was never verified — the two amber notes. The REMOVAL disclosure is not
    // scanned here: it mounts only after a click, this table takes one entry per screen
    // file, and everything inside it is a shared primitive swept elsewhere
    // (`TypedConfirmation`, `NoticeBox`, `ActionButton`). Its behaviour is driven in
    // tests/adminAccountManagement.test.tsx.
    file: "admin/tenants/[tenantId]/members/page.tsx",
    realm: "admin",
    element: () => <TenantMembersPage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      // People merges members and invitations (D-661). TWO invitations on purpose — one
      // freshly minted and one re-sent four times — so both readings of the send counter
      // render.
      "/v1/admin/tenants/t1/invitations": PENDING_INVITATIONS,
      "/v1/admin/tenants/t1/members": [
        {
          user_id: "u-owner",
          name: "Lakshmi Rao",
          email: "lakshmi@sri-traders.example",
          role: "owner",
          joined_at: "2026-06-02T05:30:00Z",
          email_verified: true,
          deactivated: false,
          leads_assigned: 0,
        },
        {
          user_id: "u-staff",
          name: "Anitha Kumar",
          email: "anitha@sri-traders.example",
          role: "staff",
          joined_at: "2026-07-14T05:30:00Z",
          email_verified: true,
          deactivated: false,
          leads_assigned: 9,
        },
        {
          user_id: "u-gone",
          name: null,
          email: "former@sri-traders.example",
          role: "staff",
          joined_at: "2026-05-01T05:30:00Z",
          email_verified: false,
          deactivated: true,
          leads_assigned: 2,
        },
      ],
    },
  },
  {
    // The form's RESTING shape: three controls, the frozen slug row, and the vertical
    // dropdown built from the server's own list. The typed confirmation only mounts once
    // the address is edited, which this sweep cannot reach — it is `TypedConfirmation`,
    // the shared primitive, and its markup is identical wherever it appears.
    file: "admin/tenants/[tenantId]/profile/page.tsx",
    realm: "admin",
    element: () => <TenantProfilePage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      "/v1/admin/tenants/t1/profile": TENANT_PROFILE,
      "/v1/admin/tenants/t1/business-profile": adminBusinessProfileFixture(),
    },
  },
  {
    file: "admin/tenants/[tenantId]/lead-details/page.tsx",
    realm: "admin",
    element: () => <TenantLeadDetailsPage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      "/v1/admin/tenants/t1/lead-fields": LEAD_FIELDS,
      "/v1/admin/tenants/t1/inbound-lines/l1/notes": LINE_NOTES,
    },
  },
  {
    // The Agents section's index (D-661): one link row per agent.
    file: "admin/tenants/[tenantId]/agents/page.tsx",
    realm: "admin",
    element: () => <TenantAgentsPage params={tenant} />,
    routes: { ...TENANT_ROUTES, "/v1/admin/organizations/t1/llm-defaults": LLM_DEFAULTS },
  },
  {
    file: "admin/tenants/[tenantId]/kyc/page.tsx",
    realm: "admin",
    // In the client shell's page top, which draws this page's own title as the `h2` its panels sit under.
    element: () => (
      <PageTopFrame on level={2} title="Identity & approval">
        <TenantKycPage params={tenant} />
      </PageTopFrame>
    ),
    routes: { ...TENANT_ROUTES, "/v1/admin/tenants/t1/kyc": ADMIN_KYC },
  },
  {
    file: "admin/tenants/[tenantId]/invoice/page.tsx",
    realm: "admin",
    element: () => <TenantInvoicePage params={tenant} />,
    routes: {
      "/v1/admin/tenants/t1": TENANT_SUMMARY,
      [`/v1/admin/tenants/t1/invoice?month=${IST_MONTH}`]: INVOICE,
    },
  },
  {
    file: "admin/tenants/[tenantId]/spend/page.tsx",
    realm: "admin",
    element: () => <TenantSpendPage params={tenant} />,
    routes: {
      // The spend-cap panel moved here from the overview (D-661): the cap read and the
      // admin identity read are in `TENANT_ROUTES`.
      ...TENANT_ROUTES,
      "/v1/admin/tenants/t1": TENANT_SUMMARY,
      [`/v1/admin/tenants/t1/spend?month=${IST_MONTH}`]: TENANT_SPEND,
    },
  },
  {
    // Swept with a client in the RED, because the losing row carries markup the healthy
    // one does not — the warning glyph and its screen-reader-only prefix.
    file: "admin/spend/page.tsx",
    realm: "admin",
    element: () => <FleetSpendPage />,
    routes: {
      [`/v1/admin/spend?month=${IST_MONTH}`]: FLEET_SPEND,
      "/v1/admin/spend/tts-speaking-rate": TTS_SPEAKING_RATE,
    },
  },
  {
    // SWEPT IN ITS ENTRY STATE, which is what this table can express: `Screen` has no
    // interaction hook, so the scan sees the campaign picker and not the form behind it —
    // the five fields, the blocker notice and the confirmation input all mount only once a
    // campaign is chosen. That half is scanned with the same axe helper from
    // `tests/adminPreferenceScrub.test.tsx`, which can drive the select first. Saying so
    // here rather than letting a green line imply the whole screen was covered.
    file: "admin/tenants/[tenantId]/dnd-scrub/page.tsx",
    realm: "admin",
    element: () => <PreferenceScrubPage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      "/v1/campaigns": [
        {
          id: "camp-1",
          name: "Diwali offer",
          classification: "promotional",
          status: "draft",
          contacts: 1200,
          connected: 0,
          consent_provenance_blocker: null,
          created_at: "2026-09-18T05:00:00Z",
          launched_at: null,
        },
      ],
      "/v1/campaigns/camp-1/launch-check": {
        ready: false,
        blockers: [
          {
            rule: "national_dnd_scrub_missing",
            reason:
              "This promotional campaign's list has not been scrubbed against the national customer preference register.",
          },
        ],
      },
    },
  },
  {
    // TWO flags on purpose: one declared-and-overridden (so the "why / set" rows, the
    // radio group and the reason field all render) and one stored-but-no-longer-declared
    // (the leftover notice). A single-flag fixture would leave half this screen's markup
    // — including a whole notice box — unscanned.
    file: "admin/tenants/[tenantId]/feature-flags/page.tsx",
    realm: "admin",
    element: () => <FeatureFlagsPage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      "/v1/admin/tenants/t1/feature-flags": FEATURE_FLAGS,
    },
  },
  {
    // A client with a default OF THEIR OWN, on purpose: it is the state that renders the
    // "from this client's own choice" resolution, the price comparison against the
    // platform default, and a live confirmation label. A client on the inherited default
    // would leave all three unscanned.
    file: "admin/tenants/[tenantId]/llm-model/page.tsx",
    realm: "admin",
    element: () => <LlmModelPage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      "/v1/admin/organizations/t1/llm-defaults": LLM_DEFAULTS,
    },
  },
  {
    // A client with a pause of its own beside rows on WHYB Voice's defaults, and an agent with
    // its own background sound, so both hints, the agent link and every row are scanned.
    file: "admin/tenants/[tenantId]/call-handling/page.tsx",
    realm: "admin",
    element: () => <TenantCallHandlingPage params={tenant} />,
    routes: {
      ...TENANT_ROUTES,
      "/v1/admin/organizations/t1/call-handling": {
        turn_silence_ms: 500,
        turn_silence_ms_effective: 500,
        end_call_on_finish: null,
        end_call_on_finish_effective: true,
        ...VOICE_OWN_NONE,
        ...VOICE_EFFECTIVE_DEFAULTS,
        agents_with_own: [
          {
            agent_id: "agent-1",
            name: "Anjali",
            turn_silence_ms: null,
            end_call_on_finish: null,
            ...VOICE_OWN_NONE,
            ambience: "office",
            ambience_volume_pct: 15,
          },
        ],
        agents_with_own_total: 1,
        bounds: CALL_HANDLING_BOUNDS,
      },
    },
  },
  {
    file: "admin/tenants/[tenantId]/agents/[agentId]/prompt/page.tsx",
    realm: "admin",
    element: () => (
      <AgentPromptPage
        params={Promise.resolve({ tenantId: "t1", agentId: "agent-1" })}
      />
    ),
    routes: {
      "/v1/agents": [AGENT],
      "/v1/admin/me": ADMIN_ME,
      "/v1/admin/tenants/t1": TENANT_SUMMARY,
      // A Studio voice, so the sweep reads the whole "How it sounds" form.
      "/v1/admin/tenants/t1/agents/agent-1/voice-tuning": {
        agent_id: "agent-1",
        studio: true,
        speed: "0.95",
        volume: null,
        emotion: "calm",
        model: "sonic-2",
        dictionary_id: null,
        options: {
          not_followed: [],
          speed_min: "0.6",
          speed_max: "1.5",
          speed_step: "0.01",
          volume_min: "0.5",
          volume_max: "2.0",
          emotions: ["neutral", "calm"],
          models: ["sonic-3.6", "sonic-2"],
          old_model: "sonic-2",
          dictionary_id_pattern: "^[A-Za-z0-9][A-Za-z0-9_-]{2,79}$",
          preview_text_max_chars: 200,
        },
      },
      "/v1/admin/tenants/t1/agents/agent-1/prompt": [
        {
          id: "v2",
          version: 2,
          notes: "challenger",
          created_at: "2026-08-01T04:00:00Z",
          active: true,
        },
        {
          id: "v1",
          version: 1,
          notes: "control",
          created_at: "2026-07-01T04:00:00Z",
          active: false,
        },
      ],
      "/v1/agents/agent-1/call-handling": AGENT_CALL_HANDLING,
      "/v1/admin/tenants/t1/agents/agent-1/reply-length": agentReplyLength(),
      "/v1/admin/tenants/t1/agents/agent-1/turn-detection": {
        agent_id: "agent-1",
        turn_detection: "timer",
        turn_detection_effective: "timer",
        console_turn_detection: "ear",
        modes: ["timer", "ear", "smart", "timer_v2"],
        turn_silence_ms_effective: 700,
        turn_silence_source: "agent",
      },
      "/v1/agents/agent-1/pending": {
        agent_id: "agent-1",
        agent_status: "live",
        published: true,
        has_pending: false,
        pending: [],
        effective_call_cap_s: 600,
        call_cap_is_platform_default: true,
        worst_case_call_cost_inr: null,
        precedence_rule: "Script decides content.",
        // Configured and live DIFFER on purpose, so the sweep covers the state with the
        // most markup in it — the two-value block plus the amber republish line. The
        // agreeing state renders a strict subset of it.
        voice: {
          configured: {
            voice_id: "sonic-3.5:ananya",
            provider: "cartesia",
            voice_tier: "studio",
            catalog: null,
          },
          live: {
            voice_id: "sonic-3.5:priya",
            provider: "cartesia",
            voice_tier: "studio",
            catalog: null,
          },
          republish_required: true,
          unnamed_note: null,
          headline:
            "Callers still hear Priya; Ananya reaches them at the next publish.",
        },
        // Unconfirmed for the same reason the voice is diverged: the sweep should walk
        // the branch that renders MORE, not the reassuring one.
        engine_verification: {
          state: "unreadable",
          confirmed: false,
          verified_at: null,
          headline:
            "The voice platform accepted this publish; it did not report back enough for us to confirm it is running it. Publish again to re-check.",
        },
      },
      "/v1/agents/lanes": {
        precedence_rule: "Script decides content.",
        lanes: [],
        call_cap_default_s: 600,
        call_cap_min_s: 60,
        call_cap_max_s: 3600,
      },
      "/v1/agents/agent-1/experiment": {
        agent_id: "agent-1",
        rules: {
          metrics: [
            { key: "call_outcome_resolved", label: "calls the agent resolved" },
          ],
          default_metric: "call_outcome_resolved",
          minimum_calls_per_variant: 40,
          split_min_bp: 500,
          split_total_bp: 10000,
          peeking_caveat: "The 95% confidence is per reading.",
        },
        experiment: null,
      },
    },
  },
];

/**
 * The first-party authentication surface (D-174) — ten screens, both realms.
 *
 * A third list rather than entries in the two above, because these screens belong to
 * NEITHER realm's shell. They bring their own `<Providers>`, they render outside
 * `ClientRealmProvider` (an auth page holds no org slug — it does not yet know who is
 * asking), and the admin ones are not inside `app/admin/layout.tsx`. `realm: "admin"`
 * below is therefore a statement about the HARNESS — `renderAdminRoute` is the one that
 * adds no realm provider — and not about which realm the screen serves; the client-realm
 * pages here are marked the same way for the same reason.
 *
 * `KNOWN_A11Y_EXEMPTIONS` is pinned empty and none of these is in `UNSWEPT_SCREENS`:
 * these get swept, not excused.
 */
const AUTHN_SCREENS: Screen[] = [
  {
    file: "(auth)/auth/sign-in/page.tsx",
    realm: "admin",
    element: () => <ClientFirstPartySignInPage />,
    // The guest audience's restore. A signed-OUT answer is the state this page is for:
    // a session found here would bounce the visitor to the account page and the sweep
    // would scan a redirect instead of a form.
    routes: { "GET /v1/auth/client/session": UNAUTHORIZED_SESSION },
  },
  {
    file: "(auth)/auth/admin/sign-in/page.tsx",
    realm: "admin",
    element: () => <AdminFirstPartySignInPage />,
    routes: { "GET /v1/auth/admin/session": UNAUTHORIZED_SESSION },
  },
  {
    file: "(auth)/auth/forgot-password/page.tsx",
    realm: "admin",
    element: () => <ClientForgotPasswordPage />,
    routes: {},
  },
  {
    file: "(auth)/auth/admin/forgot-password/page.tsx",
    realm: "admin",
    element: () => <AdminForgotPasswordPage />,
    routes: {},
  },
  {
    // Scanned WITH a token in the URL, so what axe sees is the password form rather than
    // the "this link is missing its code" branch. `useLinkToken` reads `location` in an
    // effect, so setting it before the render is what the browser hands the page.
    file: "(auth)/auth/reset-password/page.tsx",
    realm: "admin",
    element: () =>
      withLinkToken("/auth/reset-password", <ClientResetPasswordPage />),
    routes: {},
  },
  {
    file: "(auth)/auth/admin/reset-password/page.tsx",
    realm: "admin",
    element: () =>
      withLinkToken("/auth/admin/reset-password", <AdminResetPasswordPage />),
    routes: {},
  },
  {
    file: "(auth)/auth/admin/bootstrap/page.tsx",
    realm: "admin",
    element: () =>
      withLinkToken("/auth/admin/bootstrap", <AdminBootstrapPage />),
    routes: {},
  },
  {
    // Scanned with no code in the URL: the "cancelled" panel, which makes no request.
    file: "(auth)/auth/google/callback/page.tsx",
    realm: "admin",
    element: () => <GoogleCallbackPage />,
    routes: {},
  },
  {
    file: "(auth)/auth/accept-invitation/page.tsx",
    realm: "admin",
    element: () =>
      withLinkToken("/auth/accept-invitation", <AcceptInvitationPage />),
    routes: {},
  },
  {
    // The two session-management screens are scanned SIGNED IN — the gate is fail-closed,
    // so a refused session renders `SessionGate` and the sweep would never reach the
    // panels, the modal or the sign-out controls that are the reason these pages exist.
    file: "(auth)/auth/admin/page.tsx",
    realm: "admin",
    element: () => <AdminSessionPage />,
    routes: {
      "GET /v1/auth/admin/session": ADMIN_SESSION_ROW,
      "/v1/admin/me": {
        realm: "admin",
        user_id: "00000000-0000-7000-8000-0000000000ad",
        role: "superadmin",
        permissions: ["org:read"],
        email: "ops@whyb.example",
      },
    },
  },
  {
    file: "(auth)/auth/account/page.tsx",
    realm: "admin",
    element: () => <ClientAccountPage />,
    // `/v1/me` is the account block at the top of the page — which account this session is
    // in and what this person is in it. Without it the sweep would scan the refusal arm
    // and call the page covered.
    routes: { "GET /v1/auth/client/session": CLIENT_SESSION_ROW, "/v1/me": ME },
  },
];

/** Training lists the business's knowledge read-only, a pinned fact first. */
const TRAINING_TAB_ROUTES = {
  "/v1/kb/uploads": [],
  "/v1/kb/notes": { notes: [] },
  "/v1/kb/knows": {
    facts: [
      { id: "f1", text: "Red chilli powder is ₹120 for 250 g.", pinned: true, origin: "taught", created_at: "2026-10-10T09:00:00Z" },
      { id: "f2", text: "We deliver in Kukatpally.", pinned: false, origin: "taught", created_at: "2026-10-10T09:00:00Z" },
    ],
    facts_state: "live",
    items: [],
    pinned_not_yet_on: [],
  },
  "/v1/kb/teach/open": { teaching: null },
  // The practice call asks whether this account test-calls its agents (a trial or a paid one).
  "/v1/trial": { on_trial: false, paid_test_calls: false, calls_today: 0, daily_cap: 0, max_call_seconds: 0, pledge_accepted: true, shared_line: false, needs_number: false, can_call: false, minutes_used: 0 },
};

/**
 * The agent page's other tabs (D-997). Overview is swept by the screen's own entry; each
 * other tab is a separate mount and is swept under its own search, so moving a panel into
 * a tab cannot take it out of the sweep.
 */
const AGENT_WORKSPACE = CLIENT_SCREENS.find(
  (entry) => entry.file === "c/[slug]/agents/[agentId]/page.tsx",
) as Screen;
const AGENT_SECTION_SCREENS: Screen[] = ["actions", "settings", "training"].map((id) => ({
  ...AGENT_WORKSPACE,
  search: `section=${id}`,
  ...(id === "training" ? { routes: { ...AGENT_WORKSPACE.routes, ...TRAINING_TAB_ROUTES } } : {}),
  // Settings opens on the Voice section, which lists the voice platform's voices. A client
  // is sent no models (D-679).
  ...(id === "settings"
    ? {
        routes: {
          ...AGENT_WORKSPACE.routes,
          "/v1/agents/engine-catalogue": operatorEngineCatalogue({ models: [] }),
          // A Studio voice, so the sweep reads the sliders and the emotion picker (D-843).
          "/v1/agents/agent-1/voice-tuning": clientVoiceTuning("agent-1", { speed: "1.10" }),
        },
      }
    : {}),
}));
// The page with its tour open (D-855): `?tour=1` opens it on mount, as the first-call link does.
AGENT_SECTION_SCREENS.push({ ...AGENT_WORKSPACE, search: "tour=1" });

/**
 * The platform-configuration screen's other sections (D-661). Calling is swept by the
 * screen's own entry; each other section mounts its own panels and is swept under its own
 * search, so moving a panel into a section cannot take it out of the sweep.
 */
const OPS_CONFIG_SCREEN = ADMIN_SCREENS.find((entry) => entry.file === "admin/ops/config/page.tsx") as Screen;
const OPS_CONFIG_SECTION_SCREENS: Screen[] = [
  "voices-models",
  "billing",
  "compliance",
  "messaging",
  "integrations",
  "access",
  "platform",
  "credentials",
].map((id) => ({ ...OPS_CONFIG_SCREEN, search: `section=${id}` }));

/**
 * The admin agent page's other sections (D-661, a settings layout like the client's):
 * Live is swept by the screen's own entry; each other section is its own mount.
 */
const ADMIN_AGENT_PAGE = ADMIN_SCREENS.find(
  (entry) => entry.file === "admin/tenants/[tenantId]/agents/[agentId]/prompt/page.tsx",
) as Screen;
const ADMIN_AGENT_SECTION_SCREENS: Screen[] = [
  "script",
  "told",
  "voice",
  "model",
  "limits",
  "test",
].map((id) => ({
  ...ADMIN_AGENT_PAGE,
  search: `section=${id}`,
  // The Voice and Model sections list the voice platform's voices and its real models,
  // with their makers' marks.
  ...(id === "model" || id === "voice"
    ? { routes: { ...ADMIN_AGENT_PAGE.routes, "/v1/agents/engine-catalogue": operatorEngineCatalogue() } }
    : {}),
  ...(id === "told"
    ? {
        routes: {
          ...ADMIN_AGENT_PAGE.routes,
          "/v1/admin/tenants/t1/agents/agent-1/prompt/layers": agentPromptLayers(),
        },
      }
    : {}),
}));

export const SCREENS: Screen[] = [
  ...CLIENT_SCREENS,
  ...AGENT_SECTION_SCREENS,
  ...ADMIN_SCREENS,
  ...ADMIN_AGENT_SECTION_SCREENS,
  ...OPS_CONFIG_SECTION_SCREENS,
  ...AUTHN_SCREENS,
];

describe("every screen is scanned by axe", () => {
  it.each(SCREENS.map((s) => [s.search ? `${s.file}?${s.search}` : s.file, s] as const))(
    "%s",
    async (_file, screen) => {
      nav.params = new URLSearchParams(screen.search ?? "");
      const { container } =
        screen.realm === "client"
          ? await renderClientPage(screen.element(), screen.routes)
          : // `renderAdminRoute`, not `renderAdminPage`: several admin screens read
            // `use(params)` and therefore SUSPEND on first paint, which a bare synchronous
            // render leaves as an empty container.
            await renderAdminRoute(screen.element(), screen.routes);
      // Let every TanStack query resolve before scanning. Neither `renderClientPage` (which
      // only awaits the Suspense boundary) nor `renderAdminPage` (synchronous by design)
      // waits for the network, so without this the scan sees SKELETONS — which is the
      // vacuous pass `assertScreenRendered` refuses. A macrotask is enough: `stubApi`
      // answers from memory, so the only thing outstanding is React's own flush. Three
      // rounds, because a screen may CHAIN reads: the Voices page asks the hosted list first
      // and only then reads the catalogue it decided on (D-687).
      for (let round = 0; round < 3; round += 1) {
        await act(async () => {
          await new Promise((resolve) => setTimeout(resolve, 0));
        });
      }
      await expectNoA11yViolations(container, screen.file);
    },
  );
});

describe("the gate cannot quietly fall behind", () => {
  /**
   * The guard that makes the sweep a RULE rather than a list somebody once wrote.
   *
   * Without it, the sweep is only ever as complete as the last person's memory, and a
   * new screen ships unscanned while this file still reports green — the "guardrail that
   * looks like progress" CLAUDE.md warns about.
   */
  it("covers every screen the router serves", () => {
    const swept = new Set(SCREENS.map((s) => s.file));
    const missing = routePagesOnDisk().filter(
      (p) => !swept.has(p) && !Object.hasOwn(UNSWEPT_SCREENS, p),
    );
    expect(
      missing,
      `these route screens are not scanned for accessibility:\n  ${missing.join("\n  ")}\n` +
        `Add each to SCREENS in tests/a11y.test.tsx, or to UNSWEPT_SCREENS in tests/a11y.ts ` +
        `with a reason and what closes it.`,
    ).toEqual([]);
  });

  it("names no screen that no longer exists", () => {
    const onDisk = new Set(routePagesOnDisk());
    const ghosts = Object.keys(UNSWEPT_SCREENS).filter((p) => !onDisk.has(p));
    expect(
      ghosts,
      `UNSWEPT_SCREENS names screens that are gone: ${ghosts.join(", ")}`,
    ).toEqual([]);
  });

  /**
   * A waiver that has stopped firing is either fixed or pointing at deleted markup, and
   * either way leaving it teaches the next reader that the table is decorative. Same
   * role as `check_coverage_ratchet.stale_waivers`.
   */
  it("holds no exemption that has stopped applying", () => {
    const stale = staleExemptions();
    expect(
      stale,
      `KNOWN_A11Y_EXEMPTIONS entries that no longer match any violation — the markup was ` +
        `fixed or removed, so delete them: ${stale.join(", ")}`,
    ).toEqual([]);
  });

  /**
   * Raising the exemption count must cost a visible diff in a TEST as well as in the
   * table, so it is reviewed on its merits. The pin `check_coverage_ratchet`'s
   * `RAISED_BUDGETS` and `check_redaction_exposure`'s `KNOWN_SAFE_FIELDS` both carry.
   */
  it("pins the exemption set", () => {
    expect(Object.keys(KNOWN_A11Y_EXEMPTIONS).sort()).toEqual([]);
  });
});
