import type { Metadata } from "next";
import Link from "next/link";

import { Band, Chapter, HOME } from "@/components/marketing/home/band";
import { KeptList, type Kept } from "@/components/marketing/estate/blocks";
import { ClosingCta, INLINE_LINK, MarketingPage } from "@/components/marketing/pageShell";
import { JumpLinks, PageHero } from "@/components/marketing/why/pageHero";
import { publicPageMetadata } from "@/lib/seo/metadata";

/**
 * `/trust` — "the rules on every dial" (master plan W11.1, D-1056).
 *
 * Each line is a claim, how the product keeps it, and the section of a published document
 * that states it. Only what the code does today is here, checked against the code it names:
 *
 * - truthful answers: `compose_engine_prompt` and the publish verifier (hard rule 5);
 * - opening notices: `organizations.notice_ai_enabled` / `notice_recording_enabled`, both
 *   `server_default=false()` (D-1021). The page says the default rather than implying every
 *   call announces itself, which it does not;
 * - do-not-call: one dispatch gate (`compliance/service.check_dispatch`) for every dial,
 *   mid-call opt-out (`compliance/optout.py`), the platform-wide list
 *   (`compliance/national_dnd_routes.global_router`);
 * - the national scrub: NO scrub has been run (the telemarketer registration is outstanding,
 *   R-01), so the page says only what is true, that a promotional campaign is refused until
 *   one is recorded (`national_dnd_scrub_missing`);
 * - consent per list: `campaigns/service` refuses a list with no source and date, or one
 *   older than `campaign_consent_max_age_days` (365 by default, ours and not the law's);
 * - one person per day: `person_daily_call_cap`, 3 by default (D-1046);
 * - retention: `compliance/retention_defaults.py`, with the recording floor a DB CHECK;
 * - refunds: `/legal/refunds` §3; the status page: `/status`.
 *
 * Deliberately absent: the A2P declaration (true only once W0.1 and the filings are), any
 * India residency claim, any certification, and "no vendor trains on your data", which the
 * sub-processor page narrows for the post-call reader. No superlatives.
 */
export const metadata: Metadata = publicPageMetadata({
  path: "/trust",
  title: "The rules on every dial — WHYB Voice",
  description:
    "Each rule a WHYB Voice call keeps, how the product keeps it, and the published document " +
    "that says so. No certification claimed, no superlatives.",
});

const SECTIONS = [
  { href: "#on-the-call", label: "On the call" },
  { href: "#who-is-called", label: "Who is called" },
  { href: "#afterwards", label: "Afterwards" },
  { href: "#money", label: "Money and uptime" },
  { href: "#not-claimed", label: "What we do not claim" },
] as const;

const ON_THE_CALL: readonly Kept[] = [
  {
    claim: "Asked if it is an AI, it says yes",
    how:
      "The truthful answer to “am I speaking to an AI?” and “is this call recorded?” is added " +
      "above your script every time an agent is published. A publish whose instructions lack " +
      "it is refused, and live agents are checked for it again afterwards.",
    source: { href: "/legal/acceptable-use#disclosure", label: "Disclosure, in full" },
  },
  {
    claim: "What it says first is your choice",
    how:
      "Whether an agent volunteers that it is an AI, or that the call is recorded, at the start " +
      "of a call is two switches on your account, and both start off. Switched on, the notice " +
      "is said in the agent’s own opening line.",
    source: { href: "/legal/acceptable-use#disclosure", label: "What you are responsible for" },
  },
  {
    claim: "Outbound calls between 9am and 9pm",
    how:
      "Fixed by the platform in Indian time, not a setting you can raise. A campaign, a call to a " +
      "new lead and a call-back all wait for the window.",
    source: { href: "/legal/acceptable-use#hours", label: "Calling hours" },
  },
];

const WHO_IS_CALLED: readonly Kept[] = [
  {
    claim: "Do-not-call is checked before every dial",
    how:
      "One check stands in front of every way a call goes out: test calls, campaigns, new-lead " +
      "calls, call-backs and follow-ups. Someone who asks on a call to be left alone is added " +
      "to your list at once.",
    source: { href: "/legal/acceptable-use#dnd", label: "Do-not-call" },
  },
  {
    claim: "Some numbers no account may call",
    how:
      "Beside your own list there is a platform-wide one that we keep. You can see its entries " +
      "and cannot remove them.",
    source: { href: "/legal/acceptable-use#dnd", label: "Do-not-call" },
  },
  {
    claim: "Promotional lists wait for a national scrub",
    how:
      "A campaign filed as promotional is refused until a national preference scrub of its list " +
      "is on record. Service and transactional campaigns are not held by this.",
    source: { href: "/legal/acceptable-use#registrations", label: "Registrations" },
  },
  {
    claim: "Every list says where it came from",
    how:
      "A campaign cannot start without its list’s source and the date the contacts agreed to be " +
      "called. A date older than a year is refused by default; the year is our setting, not a " +
      "figure from any law.",
    source: { href: "/legal/acceptable-use#consent", label: "Consent" },
  },
  {
    claim: "No one is rung over and over",
    how:
      "One account calls one number at most three times in any 24 hours by default, counting " +
      "every way it calls.",
  },
  {
    claim: "Outbound needs a verified business",
    how:
      "Before the first outbound call we verify the business behind the account and its owner " +
      "accepts a no-cold-calls pledge. Answering incoming calls is never held by either.",
    source: { href: "/legal/terms#your-responsibilities", label: "Your responsibilities" },
  },
];

const AFTERWARDS: readonly Kept[] = [
  {
    claim: "Transcripts are masked on screen",
    how:
      "Numbers and identifiers in a transcript are masked wherever it is shown. Reading the full " +
      "text takes the right role and writes an entry naming who read it.",
    source: { href: "/legal/privacy#redaction", label: "Redaction" },
  },
  {
    claim: "Data is kept for a limited time",
    how:
      "By default recordings are deleted after 90 days, which is also a floor the database " +
      "enforces; transcripts are anonymised after a year, leads after three years and the " +
      "consent log after seven.",
    source: { href: "/legal/privacy#retention", label: "Retention" },
  },
  {
    claim: "Deleting a person is a button",
    how:
      "When one of your customers asks you to delete what is held about them, your dashboard " +
      "does it and gives you a certificate of what was destroyed and when.",
    source: { href: "/legal/privacy#rights", label: "Rights" },
  },
  {
    claim: "Every vendor kind is published",
    how:
      "The sub-processor page lists each kind of vendor, what it receives and where, before you " +
      "sign. A named list is available on request.",
    source: { href: "/legal/subprocessors#named-list", label: "The named list" },
  },
];

const MONEY: readonly Kept[] = [
  {
    claim: "One refund policy",
    how:
      "A top-up taken by mistake, an automatic recharge included, is refunded up to the part you " +
      "have not spent if you ask within 30 days. Duplicate charges are refunded without asking.",
    source: { href: "/legal/refunds#refundable", label: "What we refund" },
  },
  {
    claim: "A public status page",
    how: "Whether calls, numbers, the dashboard and the assistant are working, with any incident we post.",
    source: { href: "/status", label: "Status" },
  },
];

const NOT_CLAIMED: readonly string[] = [
  "We hold no security certification, and this site does not imply one.",
  "We make no claim that your data stays in India. The sub-processor page says where each kind of vendor processes it.",
  "We do not promise that no vendor trains on what it receives. The terms of the company that reads each transcript after a call permit it, and the sub-processor page says so.",
  "We do not claim an agent volunteers that it is an AI on every call. That is your switch, and it starts off.",
];

export default function TrustPage() {
  return (
    <MarketingPage>
      <PageHero
        label="The rules on every dial"
        title="What every call keeps to, and how"
        lede="Each line below is something the product does today, how it does it, and the published document that says it in full."
        nav={<JumpLinks links={SECTIONS} />}
      />

      <Chapter tone="app">
        <Band id="on-the-call" eyebrow="On the call" title="What the caller hears">
          <KeptList items={ON_THE_CALL} />
        </Band>
      </Chapter>

      <Chapter tone="raised">
        <Band id="who-is-called" eyebrow="Who is called" title="Who an agent may ring">
          <KeptList items={WHO_IS_CALLED} />
        </Band>
      </Chapter>

      <Chapter tone="app">
        <Band id="afterwards" eyebrow="Afterwards" title="What happens to what was said">
          <KeptList items={AFTERWARDS} />
        </Band>
      </Chapter>

      <Chapter tone="raised">
        <Band id="money" eyebrow="Money and uptime" title="Paying, and knowing it works">
          <KeptList items={MONEY} />
        </Band>
      </Chapter>

      <Chapter tone="app">
        <Band
          id="not-claimed"
          eyebrow="What we do not claim"
          title="Four things this site will not say"
        >
          <ul className={`${HOME.contentGap} grid max-w-4xl gap-4`}>
            {NOT_CLAIMED.map((line) => (
              <li key={line} className={`${HOME.panel} text-pretty text-ink ${HOME.bodySm}`}>
                {line}
              </li>
            ))}
          </ul>
          <p className={`mt-8 max-w-3xl text-pretty text-ink-muted ${HOME.bodySm}`}>
            The longer account of each part of a call is on the{" "}
            <Link href="/security" className={INLINE_LINK}>
              security page
            </Link>
            .
          </p>
        </Band>
      </Chapter>

      <ClosingCta line="Ask us how any rule here is kept" />
    </MarketingPage>
  );
}
