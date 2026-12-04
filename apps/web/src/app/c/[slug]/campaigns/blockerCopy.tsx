import type { NoticeTone } from "@/components/ui";
import { type CampaignSummary, type PauseReason } from "@/lib/api/campaigns";
import { lookup } from "@/lib/lookup";

/**
 * WHAT THE GATE REFUSED, IN THE CLIENT'S WORDS, and where each refusal is fixed.
 *
 * Keyed by the compliance gate's own rule names. The same table serves the launch
 * checklist (`LaunchGate`) and a running campaign's "Not calling" notice
 * (`CampaignStateNotice`), because both render the server's `blockers` for one campaign.
 *
 * This table wins over the server's `reason` because the server writes for an operator
 * ("The agent must be published first.") and this says what the client does next and whose
 * desk it is on. A rule with no entry falls back to the server's sentence, which is terse
 * but true. `tests/campaignBlockerCopy.test.ts` fails on a key the gate no longer emits.
 *
 * `text` is the one line shown by default and must be TRUE ON ITS OWN: a fact the client
 * would act on differently (inbound stopping with outbound, a bought list never being
 * called) stays in it. `why` is the longer reason, shown only behind "Why?" (founder,
 * 28 Oct 2026: short lines and buttons, explanations behind a tap).
 *
 * Rules whose server sentence carries the state (KYC, the pledge) get one short line and
 * keep that sentence whole behind "Why?" (`whyFromServer`), so the state ("submitted",
 * "rejected") is still there for the client who asks. The consent age has no entry.
 */
export type BlockerNote = {
  text: string;
  why?: string;
  /** "Why?" shows the server's own sentence, which names the state this line cannot. */
  whyFromServer?: true;
  owner?: "calevate" | "client";
};

/**
 * A promotional campaign's national check while Calevate's telemarketer registration is
 * not live (D-838): the check can never be run, so "we handle this" would be untrue. The
 * client's move is to make it a service campaign (`compliance/registration.
 * PROMOTIONAL_UNAVAILABLE_REASON` says the same on the server).
 */
export const PROMOTIONAL_UNAVAILABLE_NOTE: BlockerNote = {
  text: "Promotional calls are not available yet.",
  why:
    "They need a national do-not-disturb check that only a registered telemarketer can run, " +
    "and that registration is not in place. Make this a service campaign to call your own customers.",
  owner: "client",
};

const NATIONAL_CHECK_RULES = ["national_dnd_scrub_missing", "national_dnd_scrub_expired"];

/**
 * The note for one blocker. `promotionalOpen` is whether Calevate's telemarketer
 * registration is live (`usePeRegistration().calevate_tm_active`); while it is not, the
 * national check rules say promotional calls are unavailable instead of "we handle this".
 */
export function blockerNote(
  rule: string,
  { promotionalOpen }: { promotionalOpen: boolean | null },
): BlockerNote | undefined {
  if (NATIONAL_CHECK_RULES.includes(rule) && promotionalOpen === false) return PROMOTIONAL_UNAVAILABLE_NOTE;
  return lookup(BLOCKER_COPY, rule);
}

export const BLOCKER_COPY: Record<string, BlockerNote> = {
  status: { text: "This campaign has already started." },
  agent_not_live: { text: "Put your agent live first.", owner: "client" },
  agent_archived: {
    text: "This campaign's agent is archived.",
    why: "Restore the agent in Agents, or edit the campaign to use another agent.",
    owner: "client",
  },
  agent_missing: {
    text: "This campaign's agent was deleted.",
    why: "Edit the campaign and choose another agent.",
    owner: "client",
  },
  // The setups in use are listed under it, each a link with what frees it (`SlotHolders`).
  engine_agent_allowance_full: {
    text: "Starting needs a free calling setup. All are in use.",
    owner: "client",
  },
  agent_inbound_only: {
    text: "This agent only answers calls.",
    why: "Choose an agent that makes calls, or change this one in Agents.",
    owner: "client",
  },
  disclosure_missing: {
    text: "Your agent needs its AI disclosure line.",
    why: "Every call carries a line saying the caller is speaking to an AI.",
    owner: "client",
  },
  classification_not_campaignable: {
    text: "Choose Service or Promotional for this campaign.",
    why: "It is filed as transactional, which a campaign can't be.",
    owner: "client",
  },
  no_contacts: { text: "Add the people to call.", owner: "client" },
  all_contacts_dnc: {
    text: "Everyone here is on your do-not-call list.",
    why: "Nobody is left to call. Add other people.",
    owner: "client",
  },
  number_not_in_agent_account: {
    text: "Your number is still being moved to your account.",
    why: "Calevate moves it. Nothing to do on your side.",
    owner: "calevate",
  },
  number_not_on_carrier: {
    text: "Your number can't make calls any more.",
    why: "Get a new number and the campaign goes on by itself.",
    owner: "client",
  },
  number_missing: {
    text: "Get a phone number to call from.",
    why: "You have no number that can make calls yet.",
    owner: "client",
  },
  number_inbound_only: {
    text: "Your chosen number only receives calls.",
    why: "Choose a number that can make calls, or none to use your agent's own.",
    owner: "client",
  },
  trial_campaigns_unavailable: {
    text: "Add credit to use campaigns.",
    why: "During your free trial, try your agents with test calls from your dashboard.",
    owner: "client",
  },
  // An empty wallet silences answering as well as dialling (D-551), so the short line says
  // both halves; that one payment undoes both is in "Why?".
  no_credits: {
    text: "Out of credit. Calls in and out have stopped.",
    why: "Your agents are not answering incoming calls either. Add credit and both start again straight away.",
    owner: "client",
  },
  spend_cap: {
    text: "Monthly spending limit reached. Calls to you still work.",
    why: "Outgoing calls stop until the limit is raised or the month turns over.",
    owner: "client",
  },
  platform_fee_overdue: {
    text: "Platform fee unpaid. Outgoing calls paused.",
    why: "Pay it from Billing and calls start again.",
    owner: "client",
  },
  payment_dispute: {
    text: "A payment is disputed. Outgoing calls paused.",
    why: "We are sorting it out with you.",
    owner: "calevate",
  },
  agreements_not_accepted: { text: "Accept the updated terms.", owner: "client" },
  account_suspended: {
    text: "This account is suspended. It can't make calls.",
    why: "Contact us to find out why.",
    owner: "calevate",
  },
  account_closed: { text: "This account is closed. It can't make calls.", owner: "calevate" },
  national_dnd_scrub_missing: {
    text: "Waiting for today's national do-not-disturb check.",
    why:
      "Promotional calls go out only after the list is checked against the national " +
      "do-not-disturb register that day. A service campaign does not need it.",
    owner: "calevate",
  },
  national_dnd_scrub_expired: {
    text: "Today's national do-not-disturb check is due.",
    why: "The check lasts until midnight, and today's has not been recorded for this list yet.",
    owner: "calevate",
  },
  big_red_switch: {
    text: "Outgoing calls are paused for everyone. Nothing to do.",
    why: "Calevate paused outgoing calls for a while. Calls continue when it lifts.",
    owner: "calevate",
  },
  consent_provenance_missing: {
    text: "Say where this list came from.",
    why: "A list we can't trace to people agreeing to be called can't be called.",
    owner: "client",
  },
  consent_source_refused: {
    text: "We don't call bought or rented lists.",
    why: "Nobody on them agreed to hear from you. If that answer was a mistake, correct it below.",
    owner: "client",
  },
  // L3-09: one line each; the server's sentence, which names the state, is behind "Why?".
  kyc_missing: { text: "Verify your business first.", whyFromServer: true, owner: "client" },
  kyc_not_verified: { text: "Your business is not verified yet.", whyFromServer: true, owner: "client" },
  kyc_digilocker_required: { text: "Verify the owner with DigiLocker.", whyFromServer: true, owner: "client" },
  outbound_pledge_missing: { text: "Accept the no-cold-calls promise.", whyFromServer: true, owner: "client" },
  outbound_pledge_outdated: {
    text: "Accept the updated no-cold-calls promise.",
    whyFromServer: true,
    owner: "client",
  },
  // Script rebuild §3.4: a block-level script check holds Start; the lines are shown where
  // they are edited, and the row offers Pip's fix and "Show me".
  script_needs_fix: {
    text: "A line in the script needs fixing before calls can start.",
    owner: "client",
  },
  // D-943: an offer in a service call makes the whole call promotional.
  script_promotional: {
    text: "The agent's script talks about offers.",
    why: "One offer or sales line makes every call promotional, and we place service calls only. Take it out, or let Pip rewrite it.",
    owner: "client",
  },
};

/** What "Ask Pip to rewrite it" writes in Pip's ask box. Names the agent, never a person. */
export function rewritePrompt(agentName: string): string {
  return (
    `Check the script of my agent "${agentName}" for offers and selling, then rewrite those ` +
    "lines as a service call about what the person asked for."
  );
}

/** The consent rules answered by the form under the checklist (`ConsentProvenanceAnswer`). */
export const PROVENANCE_RULES = [
  "consent_provenance_missing",
  "consent_source_refused",
  "consent_too_old",
] as const;

/**
 * The same two consent rules, sized for a list row. Two entries, never one "needs
 * attention": a missing answer is a question the client can answer, a bought list is a
 * decision no answer clears.
 */
export const LIST_PROVENANCE_COPY: Record<
  NonNullable<CampaignSummary["consent_provenance_blocker"]>,
  { badge: string; tone: NoticeTone }
> = {
  consent_provenance_missing: { badge: "Needs where the list came from", tone: "warn" },
  consent_source_refused: { badge: "Can't be launched: bought list", tone: "stop" },
};

/**
 * A list row's one badge (L3-07). A bought list keeps its own refusal, which no fix on
 * the campaign's page clears; any other draft the gate holds says how many things its page
 * lists, from the same gate (`launch_blockers`), so the list never shows a draft as fine
 * that its page refuses. `launch_blockers` is null on the plain list, which does not run
 * the gate; the provenance badge stands alone there.
 */
export function listBlockerNote(
  campaign: Pick<CampaignSummary, "consent_provenance_blocker" | "launch_blockers">,
): { badge: string; tone: NoticeTone } | undefined {
  if (campaign.consent_provenance_blocker === "consent_source_refused")
    return LIST_PROVENANCE_COPY.consent_source_refused;
  const count = campaign.launch_blockers ?? 0;
  if (count > 0)
    return { badge: count === 1 ? "Can't launch yet: 1 thing to fix" : `Can't launch yet: ${count} things to fix`, tone: "warn" };
  return lookup(LIST_PROVENANCE_COPY, campaign.consent_provenance_blocker ?? null);
}

export const OWNER_BADGE: Record<NonNullable<BlockerNote["owner"]>, string> = {
  calevate: "We handle this",
  client: "You can fix this",
};

const KYC_BLOCKERS = [
  "kyc_missing",
  "kyc_not_verified",
  "kyc_digilocker_required",
  "outbound_pledge_missing",
  "outbound_pledge_outdated",
];

/**
 * D-941's calling-number refusals, fixed in the Calling numbers card. A confirmation dated in
 * the future (`a2p_declaration_not_yet_effective`) is absent: nothing is wrong with it, and
 * a link would invite confirming again.
 */
export const A2P_DECLARATION_BLOCKERS = ["a2p_declaration_missing", "a2p_number_undeclared"];

/**
 * Where a client goes to clear a rule whose fix is on an account or agent screen, for any
 * refused dial: a campaign's checklist and "Not calling" notice, and a one-off call's
 * refusal. `at` turns a path under `/c/{slug}` into a link that keeps a view-as session.
 * `agentId` is the agent the refusal is about; the rules fixed on that agent's own page
 * (an offer in its script, the truthful-answer rule gone from it) link there. Labels are
 * button words: a verb and the thing, nothing more.
 */
export function fixDestination(
  rule: string,
  at: (path: string) => string,
  agentId?: string | null,
): { href: string; label: string } | undefined {
  if ((rule === "script_promotional" || rule === "truthful_answer_drift") && agentId)
    return { href: at(`/agents/${agentId}`), label: "Open the agent" };
  if (rule === "truthful_answer_drift") return { href: at("/agents"), label: "Open Agents" };
  if (rule === "no_credits" || rule === "trial_campaigns_unavailable")
    return { href: at("/billing?tab=credits"), label: "Add credit" };
  if (rule === "spend_cap") return { href: at("/billing?tab=usage"), label: "Raise spending limit" };
  if (rule === "platform_fee_overdue") return { href: at("/billing"), label: "Pay in Billing" };
  if (rule === "agreements_not_accepted") return { href: at("/agreements"), label: "Read and accept" };
  if (KYC_BLOCKERS.includes(rule)) return { href: at("/verify-business"), label: "Verify your business" };
  if (A2P_DECLARATION_BLOCKERS.includes(rule))
    // The fragment after the realm query, so a view-as session keeps both.
    return { href: `${at("/verify-business")}#calling-numbers`, label: "Confirm your calling numbers" };
  if (rule === "number_missing" || rule === "number_not_on_carrier")
    return { href: at("/phone-number"), label: "Get a number" };
  if (rule.startsWith("number_")) return { href: at("/phone-number"), label: "Open Phone number" };
  if (rule === "agent_not_live" || rule === "agent_inbound_only" || rule === "disclosure_missing")
    return { href: at("/agents"), label: "Open Agents" };
  return undefined;
}

/** A campaign's blocker: `fixDestination`, or the campaign's own edit page for the rules it clears. */
export function blockerDestination(
  rule: string,
  at: (path: string) => string,
  campaignId: string,
  agentId?: string | null,
): { href: string; label: string } | undefined {
  const elsewhere = fixDestination(rule, at, agentId);
  if (elsewhere) return elsewhere;
  if (
    rule === "agent_archived" ||
    rule === "agent_missing" ||
    rule === "classification_not_campaignable" ||
    NATIONAL_CHECK_RULES.includes(rule)
  )
    return { href: at(`/campaigns/${campaignId}/edit`), label: "Edit campaign" };
  return undefined;
}

/**
 * A rule fixed on the campaign's own page rather than another screen: the checklist row
 * gets a button that opens or jumps to the control that clears it.
 */
export function blockerInPage(
  rule: string,
): "add-people" | "list-source" | "rewrite" | "fix-script" | undefined {
  if (rule === "no_contacts" || rule === "all_contacts_dnc") return "add-people";
  if (rule === "script_promotional") return "rewrite";
  if (rule === "script_needs_fix") return "fix-script";
  if ((PROVENANCE_RULES as readonly string[]).includes(rule)) return "list-source";
  return undefined;
}

/**
 * A running campaign while the phone service is not answering (`GET /v1/phone-service`):
 * nothing rings, and nothing is asked of the owner. Kept apart from `PAUSE_COPY.person`
 * so it never reads as a pause they made or must undo.
 */
export const OUTAGE_WAIT = {
  title: "Waiting for the phone service",
  text: "Calls resume by themselves, from where they stopped.",
} as const;

/**
 * Why a paused campaign is paused, one line each (`ProgressOut.pause_reason`). Every
 * automatic pause names itself; a person's pause is the plain word.
 */
export const PAUSE_COPY: Record<PauseReason, { title: string; text: string }> = {
  person: { title: "Paused", text: "Resume to carry on where it stopped." },
  maintenance: {
    title: "Paused for maintenance",
    text: "Planned work. It resumes by itself.",
  },
  healer: {
    title: "Paused while we fix a problem",
    text: "It resumes by itself once fixed.",
  },
  complaint_spike: {
    title: "Paused: too many people asked not to be called",
    text: "Read what they said, then confirm below.",
  },
  out_of_credit: {
    title: "Paused: out of credit",
    text: "It resumes by itself when you add credit.",
  },
  spend_cap: {
    title: "Paused: monthly spending limit reached",
    text: "Raise the limit, or wait for next month.",
  },
};
