import type { Metadata } from "next";

import { Band, Chapter } from "@/components/marketing/home/band";
import { KeptList, WorkedMonthBand, type Kept } from "@/components/marketing/estate/blocks";
import { ClosingCta, MarketingPage } from "@/components/marketing/pageShell";
import { JumpLinks, PageHero } from "@/components/marketing/why/pageHero";
import { fetchPublicRateCard } from "@/lib/api/rateCard";
import { GST_STATUS_SENTENCE } from "@/lib/gstStatus";
import { publicPageMetadata } from "@/lib/seo/metadata";

/**
 * `/at-a-glance` — the one-page sales sheet (master plan W11.7, D-1056): what the product
 * already does that a buyer should hear, each line with where it is kept. Every line was
 * checked against the code it rests on:
 *
 * - per-minute prepaid, an unanswered call costs nothing: `lib/workedMonth.WORKED_MONTH_CAVEAT`;
 * - no GST: `lib/gstStatus.GST_STATUS_SENTENCE` (the one sentence, imported, never retyped);
 * - auto-recharge: `billing/auto_recharge_routes`; cost per result: `billing/CostPerResult`
 *   (D-944); the mistaken top-up refund: `/legal/refunds` §3;
 * - your own number forwarded to an agent: `apps/api/forwarding` (D-746);
 * - the seven in-call actions: `actions/models.ACTION_KINDS` (D-700);
 * - signed webhooks, required idempotency, problem+json errors: `docs/WEBHOOKS.md` §1.4,
 *   `public_api/routes.py`, `core/errors.py`.
 *
 * Left off because nothing in the tree establishes them for a public line: a number of calls
 * at once included in the price, and integrations built by the assistant.
 */
export const metadata: Metadata = publicPageMetadata({
  path: "/at-a-glance",
  title: "WHYB Voice at a glance",
  description:
    "What WHYB Voice already does, on one page: how you pay, who is called, what happens to " +
    "the data, and what a developer gets. Each line says where it is kept.",
});

const SECTIONS = [
  { href: "#paying", label: "Paying" },
  { href: "#calling", label: "Calling" },
  { href: "#data", label: "Your data" },
  { href: "#building", label: "Building on it" },
  { href: "#worked-month", label: "A month, priced" },
] as const;

const PAYING: readonly Kept[] = [
  {
    claim: "You pay for minutes of talk",
    how:
      "Prepaid credit, spent by the minute your agents are on a call. A call nobody answers " +
      "costs nothing.",
    source: { href: "/pricing", label: "The rate card" },
  },
  { claim: "No GST on top", how: GST_STATUS_SENTENCE, source: { href: "/legal/terms#gst", label: "GST" } },
  {
    claim: "Top-ups on autopilot, if you want them",
    how: "Switch on an automatic recharge and the balance is topped up when it runs low.",
  },
  {
    claim: "What each result cost",
    how:
      "Your billing screen divides what you spent by answered calls, interested leads and the " +
      "results you chose as your goal, over the last 7 or 30 days.",
  },
  {
    claim: "A mistaken top-up comes back",
    how: "Up to the part you have not spent, if you ask within 30 days.",
    source: { href: "/legal/refunds#refundable", label: "What we refund" },
  },
];

const CALLING: readonly Kept[] = [
  {
    claim: "Keep the number your customers know",
    how: "Forward your existing business number to your agent; callers ring the number they always have.",
  },
  {
    claim: "Do-not-call on every way a call goes out",
    how: "One check before every dial, and an opt-out said on a call is added at once.",
    source: { href: "/trust#who-is-called", label: "How it is kept" },
  },
  {
    claim: "Seven things an agent can do during a call",
    how:
      "Look up who is calling, book into your calendar, send a WhatsApp, send a payment link, " +
      "write to a spreadsheet, update your CRM, or call your own system.",
    source: { href: "/solutions", label: "The jobs it does" },
  },
];

const DATA: readonly Kept[] = [
  {
    claim: "A consent record for every number",
    how: "Each permission given, declined or withdrawn is written to a log nothing can edit afterwards.",
    source: { href: "/legal/privacy#retention", label: "How long it is kept" },
  },
  {
    claim: "Erasure from your own dashboard",
    how: "Delete a person when they ask, and receive a certificate of what was destroyed and when.",
    source: { href: "/legal/privacy#rights", label: "Rights" },
  },
  {
    claim: "Limits on how long anything is kept",
    how: "Recordings for 90 days by default, transcripts anonymised after a year.",
    source: { href: "/legal/privacy#retention", label: "Retention" },
  },
  {
    claim: "Every kind of vendor is published",
    how: "What each kind receives and where, before you sign, with a named list on request.",
    source: { href: "/legal/subprocessors", label: "Sub-processors" },
  },
  {
    claim: "A public status page",
    how: "Whether calls, numbers and the dashboard are working right now.",
    source: { href: "/status", label: "Status" },
  },
];

const BUILDING: readonly Kept[] = [
  {
    claim: "Signed webhooks",
    how:
      "Every delivery carries an HMAC-SHA256 signature over its timestamp and body. Stop sending " +
      "to a destination with one request.",
    source: { href: "/developers#webhooks", label: "Webhooks" },
  },
  {
    claim: "Retries that cannot ring twice",
    how: "Placing a call or sending a lead needs an Idempotency-Key, so a retried request is the same request.",
    source: { href: "/developers#conventions", label: "Conventions" },
  },
  {
    claim: "Errors you can act on",
    how: "Every refusal is an RFC 9457 problem document with a stable code and what to do next.",
    source: { href: "/developers#conventions", label: "Conventions" },
  },
  {
    claim: "Leads in, with consent kept",
    how: "Leads you send go through your own lead source, so its field mapping and consent rule apply.",
    source: { href: "/developers#api", label: "The API" },
  },
];

export default async function AtAGlancePage() {
  const card = await fetchPublicRateCard();
  return (
    <MarketingPage>
      <PageHero
        label="At a glance"
        title="What you get, on one page"
        lede="Everything below works today. Each line says where it is kept or written down, so you can check it before you sign."
        nav={<JumpLinks links={SECTIONS} />}
      />
      <Chapter tone="app">
        <Band id="paying" eyebrow="Paying" title="A bill that follows the calls">
          <KeptList items={PAYING} />
        </Band>
      </Chapter>
      <Chapter tone="raised">
        <Band id="calling" eyebrow="Calling" title="Who is called, and how">
          <KeptList items={CALLING} />
        </Band>
      </Chapter>
      <Chapter tone="app">
        <Band id="data" eyebrow="Your data" title="What is kept, and for how long">
          <KeptList items={DATA} />
        </Band>
      </Chapter>
      <Chapter tone="raised">
        <Band id="building" eyebrow="Building on it" title="For whoever connects your systems">
          <KeptList items={BUILDING} />
        </Band>
      </Chapter>
      <WorkedMonthBand card={card} />
      <ClosingCta line="Try it on your own calls first" />
    </MarketingPage>
  );
}
