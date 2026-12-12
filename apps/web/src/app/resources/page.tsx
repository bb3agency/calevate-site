import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

import { ArrowRight } from "lucide-react";

import { publicPageMetadata } from "@/lib/seo/metadata";

import { Band, Chapter, HOME } from "@/components/marketing/home/band";
import {
  CARD_LINK,
  ClosingCta,
  MarketingPage,
  NUDGE_ARROW,
  PILL_LINK,
} from "@/components/marketing/pageShell";
import { LeadStatusSample, RedactedSample } from "@/components/marketing/resources/samples";
import { JumpLinks, PageHero } from "@/components/marketing/why/pageHero";
import { LEGAL_DOCUMENTS } from "@/lib/legal";

/**
 * `/resources` — where to read next, and what the words mean.
 *
 * ## WHY THIS IS NOT A BLOG, A WHITEPAPER SHELF OR A CASE-STUDY LIBRARY
 *
 * Because there is nothing to put on one. There is no client in production, so there are no
 * case studies; there is no measured benchmark, so there is no whitepaper; and a "Resources"
 * page carrying three placeholder cards is worse than no page at all — it is the empty-stub
 * defect with a nicer border. The founder's decision of 5 Sep 2026 rules the proof section
 * out entirely for the same reason, and that decision binds here.
 *
 * What a first-time buyer in this market genuinely lacks is not content marketing. It is
 * (a) a map of what is worth reading on this site and (b) a plain-language glossary,
 * because this product sits at the intersection of three vocabularies — telecom regulation,
 * CRM software and AI — and a clinic owner has no reason to know any of them. So this page
 * is those two things and nothing else.
 *
 * ## The glossary defines OUR vocabulary, never the law
 *
 * Every entry describes something in this product: a thing a client configures, a state a
 * record can be in, or a control they operate. Where a term is really a REGULATORY one —
 * the registrations outbound calling requires, what the calling-hours rule is grounded in —
 * the entry says what the PRODUCT does about it and points at the legal documents, which
 * are the instruments. A marketing page paraphrasing a TRAI obligation is exactly the
 * unverified claim hard rule 11 exists to stop, and it would be the first thing a
 * regulator's reader found.
 */
export const metadata: Metadata = publicPageMetadata({
  path: "/resources",
  title: "Resources — WHYB Voice",
  description:
    "Where to start on this site, the published legal documents, and a plain-language " +
    "glossary of the words WHYB Voice uses.",
});

/** The reading order that actually helps somebody deciding. */
const READING: readonly { href: string; title: string; body: string }[] = [
  {
    href: "/solutions",
    title: "What it does, in detail",
    body:
      "The six jobs an agent takes off your team, what you set up for each, and what each " +
      "one deliberately does not do.",
  },
  {
    href: "/industries",
    title: "What it looks like in your trade",
    body:
      "Clinics, property offices, insurance and coaching — the questions asked, the row " +
      "you receive, and which of the four have a suite of test calls behind them today.",
  },
  {
    href: "/why-whyb-voice",
    title: "Why this rather than hiring",
    body:
      "The five things a salary cannot buy, why this does not replace your sales team, and " +
      "the six sentences this website will not say.",
  },
  {
    href: "/roi",
    title: "What it would cost you",
    body:
      "The comparison against hiring, with your own volumes, the full methodology, and the " +
      "three branches where the arithmetic goes against us.",
  },
  {
    href: "/pricing",
    title: "How the bill is put together",
    // `/pricing` PUBLISHES the prepaid card, so this description may not promise a page
    // with no figure on it — that is the site contradicting itself one click apart. No
    // figure appears HERE either: this page is handed no rate card, and a rate typed into a
    // link description is the drift `lib/api/rateCard.ts` exists to prevent.
    body:
      "What is metered, how a plan is shaped, the two spending ceilings, and the published " +
      "prepaid card — a per-minute rate on each of the two voices.",
  },
  {
    href: "/security",
    title: "What happens to your customers’ data",
    body:
      "The four rules enforced on every dial, where each part of a call runs, who can see " +
      "what, and the awkward calls an agent is tested against.",
  },
  {
    href: "/trust",
    title: "The rules on every dial",
    body: "Each rule a call keeps, how the product keeps it, and the document that says it.",
  },
  {
    href: "/jobs/receptionist",
    title: "One job at a time",
    body:
      "Answering your phone, calling back missed calls, calling new leads, calling a list " +
      "and reminding before a date.",
  },
  {
    href: "/business-types",
    title: "The kinds of business",
    body: "What an agent writes down for each kind of business you can choose at signup.",
  },
];

/**
 * The words this product uses, in plain language.
 *
 * Each is a thing in the product. The two regulatory-adjacent entries deliberately describe
 * the PRODUCT's behaviour and route to the documents rather than paraphrasing a rule.
 */
const GLOSSARY: readonly { term: string; detail: string; sample?: ReactNode }[] = [
  {
    term: "Agent",
    detail:
      "One configured AI that answers or makes calls for you. A business can have several " +
      "— a receptionist for the main line and a separate one that works a list, for " +
      "instance — each with its own language, its own opening line and its own questions.",
  },
  {
    term: "Your columns",
    detail:
      "The list of things you said you needed to know from every caller. It is the single " +
      "most important thing you set up: it becomes the columns of your leads list, the " +
      "headings of the spreadsheet you download, and the fields sent to your CRM.",
  },
  {
    term: "Lead status",
    detail:
      "How interested somebody turned out to be: new, contacted, interested, hot, won or " +
      "lost. A fixed set rather than free text, so two people reading the same list read " +
      "the same thing.",
    sample: <LeadStatusSample />,
  },
  {
    term: "Campaign",
    detail:
      "A list of numbers the agent works through, with the times it may run. It is a draft " +
      "until a person launches it, it can be paused, and a no-answer goes back on a retry " +
      "ladder rather than being lost.",
  },
  {
    term: "Compliance gate",
    detail:
      // The refusals named here are `compliance/service.check_dispatch`'s own items,
      // including 2c (`compliance/kyc.py`, `compliance/outbound_pledge.py`). A glossary
      // entry that lists some of them reads as the whole list.
      "The check that runs before a campaign may start and before every dial. It is what " +
      "refuses a call outside 9am–9pm, a number on your do-not-call list, an account " +
      "whose business identity we have not verified, and an account whose owner has not " +
      "accepted the current no-cold-calls pledge. It is not a warning; the dial does not " +
      "happen.",
  },
  {
    term: "Do-not-call list",
    detail:
      "Numbers that must not be rung. Yours, scrubbed before every dispatch. You can add " +
      "numbers and remove ones you added — but an entry recording a caller’s own request " +
      "to be removed is not removable by anybody, because it was not our decision or " +
      "yours to begin with.",
  },
  {
    term: "Registration (DLT)",
    detail:
      "The register of commercial callers that India's telecom access providers run, for " +
      "businesses and for the telemarketers who place calls for them. The product does " +
      "not ask for a DLT registration before your agent calls out: it asks for a " +
      "verified business identity and an accepted no-cold-calls pledge. Inbound " +
      "answering is not affected. What the obligation itself is belongs in the terms " +
      "rather than in a paragraph here.",
  },
  {
    term: "Callback",
    detail:
      "A time a caller asked to be rung back at, booked by the agent during the call. It " +
      "is dialled at that time. If it cannot be placed it settles with a visible reason " +
      "instead of retrying quietly for ever.",
  },
  {
    term: "Key moments",
    detail:
      "Timestamps into a recording — where the slot was agreed, where a number was given, " +
      "where somebody asked to be removed — worked out once after the call so that " +
      "jumping to the right second costs nothing.",
  },
  {
    term: "Redacted transcript",
    detail:
      "What a transcript looks like by default: numbers, IDs and card details stripped " +
      "out. Reading the raw text takes a specific role and writes an audit entry naming " +
      "who read it.",
    sample: <RedactedSample />,
  },
  {
    term: "Publishing",
    detail:
      "The moment a change you made — a new answer, a different opening line, an edited " +
      "question list — reaches live calls. Nothing you type is answering a caller until " +
      "you publish it, and the honest answers about being an AI and about recording are " +
      "attached above your script every time it happens.",
  },
  {
    /*
     * THE THREE THINGS A BUYER IS MOST LIKELY TO BE SURPRISED BY, which an entry about a
     * balance running out leaves out (D-547):
     * credit is bought in PACKS and each purchase freezes the two rates it was sold at for
     * the life of that credit (`apps/api/billing/lots.py`, rates with no UPDATE path),
     * spent oldest purchase first; it lasts 12 months from purchase, after which what is
     * left lapses (Terms 6.1 revision 19, D-840; `billing/credit_expiry.py`; credit bought
     * before 27 Oct 2026 has no term); and a call already running can take the balance slightly
     * below zero, which the next top-up clears before it opens new credit
     * (`billing/lots.py:526-531`). Terms 6.1 states the same promise in the founder's
     * approved words, so this is the plain-language twin of a term rather than a new claim.
     *
     * NO FIGURE AND NO QUALITY NAME: this page is handed no rate card, and both the rates
     * and the two voices' names come from the API (`billing/rates.py::VOICE_TIER_LABELS`).
     */
    term: "Wallet and credits",
    detail:
      "Prepaid balance, if your account runs that way, with the ledger it came out of. " +
      "You buy it in packs, and the pack you buy fixes what a minute costs on each of the " +
      "two voices for the life of that credit — a later change to our price list cannot " +
      "reprice credit you already own. It is spent oldest purchase first, and it lasts 12 " +
      "months from the day you buy it: any still unused then lapses. When it runs out, " +
      "calling stops both ways: nothing goes out, and your " +
      "agents stop answering incoming calls until you top up. We email the account owner " +
      "before it happens. A call already in progress can take it a little below zero, " +
      "and the next top-up settles that before it opens new credit.",
  },
  {
    /*
     * THE VOCABULARY D-547 ADDED, and the one word on this page a buyer will meet on their
     * first invoice without meeting it anywhere else. Two things have to be said together
     * or the entry misleads: neither voice is a degraded tier (`billing/rates.py` — the
     * old premium/value ladder was withdrawn; these are two vendors at two prices), and
     * the choice is NOT the client's (D-21: which voice reads Telugu well is an ear test,
     * so the picker is mounted in the admin realm only and the agent panel says so
     * outright). The register is the console's own — "your account manager moves it".
     *
     * THE TWO NAMES ARE NOT WRITTEN HERE. They are the API's words, carried on the rate
     * card (`VOICE_TIER_LABELS`), and this page fetches nothing — so it points at the page
     * that does rather than holding a second copy that could go stale silently.
     */
    term: "Voice quality",
    detail:
      // The client sets the voice themselves, never "tell your account manager":
      // `PATCH /v1/agents/{agent_id}/voice` is a client-realm door with `agents:write` on
      // `owner` and `staff` (D-586), and the picker is at
      // `app/c/[slug]/agents/panels/delivery.tsx`. That sentence had five copies across the
      // client-facing roots; `tests/voiceChoiceIsTheClients.test.ts` reads all five.
      "Which of two voices an agent speaks with. Neither is a cut-down version of the " +
      "other — what you hear in a demo is what a customer hears at three in the morning — " +
      "but one costs more a minute than the other, so it shows on your bill. It is set " +
      "per agent rather than for the whole account, and you choose it yourself on each " +
      "agent's own screen. Both are named, with their rates, on the price list.",
  },
  {
    term: "Spend cap",
    detail:
      "A ceiling on what an account may spend in a month. There are two — one in your " +
      "arrangement that your staff cannot raise, and one you set yourself which may be as " +
      "low as you like, including zero. The stricter of the pair applies.",
  },
  {
    term: "Quality report",
    detail:
      "A monthly report on your own agent, in your dashboard, beside the calls it was " +
      "scored on. It is allowed to say bad news: where too few calls were scored to " +
      "support a figure it prints the count instead of a percentage, and the fields your " +
      "agent does not fill reliably are listed by their own labels.",
  },
];

/** A glossary entry's anchor, so the index above the list can jump to it. */
function termId(term: string): string {
  return `term-${term
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "")}`;
}

const SECTIONS = [
  { href: "#reading", label: "Where to start" },
  { href: "#documents", label: "The documents" },
  { href: "#glossary", label: "Glossary" },
] as const;

export default function ResourcesPage() {
  return (
    <MarketingPage>
      <PageHero
        label="Resources"
        title="Where to start, and what the words mean"
        lede="No case studies and no whitepapers — there is no client in production to write one about, and we would rather say that than invent one. What is here instead is a map of the site and a glossary."
        nav={<JumpLinks links={SECTIONS} />}
      />

      {/* --- Where to start ------------------------------------------------------ */}
      <Chapter tone="app">
        <Band id="reading" eyebrow="Where to start" title="Six pages, in the order they are useful">
          <ol className={`${HOME.contentGap} grid gap-3 sm:grid-cols-2 lg:grid-cols-3`}>
            {READING.map(({ href, title, body }, i) => (
              <li key={href}>
                <Link href={href} className={`${CARD_LINK} sm:p-6`}>
                  <span className="text-sm font-semibold tabular-nums text-brand-strong dark:text-brand-bright">
                    {i + 1}
                  </span>
                  {/* Inline rather than a flex row: in a flex row a title that wraps takes
                      the full width and pushes the arrow to the far edge, away from the
                      words it belongs to. */}
                  <span className="mt-2 block text-lg font-semibold text-balance text-ink sm:text-xl">
                    {title}
                    <ArrowRight aria-hidden className={`${NUDGE_ARROW} ml-1.5 inline-block align-[-0.125em] text-ink-faint`} />
                  </span>
                  <span className="mt-2 text-base text-pretty text-ink-muted">{body}</span>
                </Link>
              </li>
            ))}
          </ol>
        </Band>
      </Chapter>

      {/* --- The documents ------------------------------------------------------- */}
      <Chapter tone="raised">
        <Band
          id="documents"
          eyebrow="The documents"
          title="Everything we publish, in full"
          lede="Which of these applies to you depends on whether you buy WHYB Voice, work for a business that does, or received a call from one — each page says so at the top."
        >
          <ul className={`${HOME.contentGap} grid gap-3 sm:grid-cols-2 lg:grid-cols-4`}>
            {LEGAL_DOCUMENTS.map((doc) => (
              <li key={doc.slug}>
                <Link href={`/legal/${doc.slug}`} className={CARD_LINK}>
                  <span className="flex items-start justify-between gap-2 text-lg font-semibold text-ink">
                    {doc.shortTitle}
                    <ArrowRight aria-hidden className={`${NUDGE_ARROW} mt-1.5 text-ink-faint`} />
                  </span>
                  <span className="mt-1.5 text-sm text-pretty text-ink-muted">{doc.summary}</span>
                </Link>
              </li>
            ))}
          </ul>
        </Band>
      </Chapter>

      {/* --- Glossary ------------------------------------------------------------ */}
      <Chapter tone="app">
        <Band
          id="glossary"
          eyebrow="Glossary"
          title="The words we use, in plain language"
          lede="Every entry is a thing in the product — something you set up, a state a record can be in, or a control you operate."
        >
          <nav aria-label="Glossary terms" className="mt-8">
            <ul className="flex flex-wrap gap-2">
              {GLOSSARY.map(({ term }) => (
                <li key={term}>
                  <a href={`#${termId(term)}`} className={PILL_LINK}>
                    {term}
                  </a>
                </li>
              ))}
            </ul>
          </nav>
          {/* Each `<dt>` is followed directly by its `<dd>`: `marketingPages.test.tsx`
              reads a definition as the dt's next sibling. */}
          <dl className={`${HOME.contentGap} grid gap-x-12 md:grid-cols-2`}>
            {GLOSSARY.map(({ term, detail, sample }) => (
              <div
                key={term}
                id={termId(term)}
                className="scroll-mt-24 border-t border-line py-6 sm:py-7"
              >
                <dt className="text-lg font-semibold text-ink sm:text-xl">{term}</dt>
                <dd className={`mt-2 text-pretty text-ink-muted ${HOME.bodySm}`}>
                  {detail}
                  {sample}
                </dd>
              </div>
            ))}
          </dl>
        </Band>
      </Chapter>

      <ClosingCta line="Still have a question this site does not answer?" />
    </MarketingPage>
  );
}
