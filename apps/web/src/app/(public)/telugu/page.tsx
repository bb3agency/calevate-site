import type { Metadata } from "next";

import { Band, Chapter, HOME } from "@/components/marketing/home/band";
import {
  DialRulesBand,
  NextReads,
  TeluguBand,
  WorkedMonthBand,
  type TeluguCopy,
} from "@/components/marketing/estate/blocks";
import { ClosingCta, MarketingPage } from "@/components/marketing/pageShell";
import { PageHero } from "@/components/marketing/why/pageHero";
import { fetchPublicRateCard } from "@/lib/api/rateCard";
import { publicPageMetadata } from "@/lib/seo/metadata";

/**
 * `/telugu` — what an agent does in Telugu (master plan W11.3, D-1056).
 *
 * In English, about Telugu. The Telugu section is the founder's to write (memory
 * no-competitor-wording; nothing machine-translated), so `TELUGU` is null and renders
 * nothing until his text is put here. Each English claim rests on code:
 *
 * - the three offered languages, Telugu first: `whyb_shared.languages.OFFERED_LANGUAGE_IDS`;
 * - the truthful answers in the call's language: `compliance/disclosure.py`, keyed by language;
 * - a Telugu booking among the tested calls: `lib/marketing/compliance.TESTED_SCENARIOS`,
 *   backed by `telugu_script_booking` in the golden transcripts;
 * - a business name in Telugu script: signup asks for a web address in English letters
 *   instead of refusing (`app/signup/page.tsx`);
 * - understanding not measured enough to publish: the same sentence `/security` makes.
 */
export const metadata: Metadata = publicPageMetadata({
  path: "/telugu",
  title: "AI phone calls in Telugu — WHYB Voice",
  description:
    "What a WHYB Voice agent does in Telugu: the languages it speaks, how it answers when " +
    "asked if it is an AI, and what we have and have not measured.",
});

/** The founder's Telugu text. Null until written; never machine-translated. */
const TELUGU: TeluguCopy | null = null;

const POINTS: readonly { title: string; body: string }[] = [
  {
    title: "Telugu, Hindi and English",
    body:
      "Each agent speaks one of the three, and Telugu is first in the list. A business can run a " +
      "Telugu agent on one line and an English one on another.",
  },
  {
    title: "Its honest answers, in the caller’s language",
    body:
      "Asked in a Telugu call whether it is an AI, or whether the call is recorded, it answers in " +
      "Telugu. Those sentences are written for each language, not translated on the call.",
  },
  {
    title: "Your name in Telugu script",
    body:
      "Type your business name as your customers write it. You are then asked for a web address " +
      "in English letters, because a web address cannot hold Telugu script.",
  },
  {
    title: "Tested on a Telugu booking",
    body:
      "Among the calls every change to how a call is read is checked against is a booking made " +
      "in Telugu.",
  },
];

export default async function TeluguPage() {
  const card = await fetchPublicRateCard();
  return (
    <MarketingPage>
      <PageHero
        label="Telugu calls"
        title="An agent that speaks Telugu"
        lede="WHYB Voice was built for businesses whose callers speak Telugu. Here is what that means on a call, and what we have not yet measured."
      />

      <Chapter tone="app">
        <Band id="on-a-call" eyebrow="On a call" title="What it does in Telugu">
          <dl className={`${HOME.contentGap} grid ${HOME.itemGap} md:grid-cols-2`}>
            {POINTS.map((point) => (
              <div key={point.title} className={HOME.panel}>
                <dt className={`${HOME.itemTitle} font-semibold text-balance text-ink`}>{point.title}</dt>
                <dd className={`mt-2 text-pretty text-ink-muted ${HOME.bodySm}`}>{point.body}</dd>
              </div>
            ))}
          </dl>
        </Band>
      </Chapter>

      <Chapter tone="raised">
        <Band id="not-measured" eyebrow="Not measured yet" title="No accuracy figure, on purpose">
          <p className={`${HOME.ledeGap} max-w-3xl text-pretty text-ink ${HOME.body}`}>
            How well the agent understands Telugu has not been measured properly enough to
            publish, so we publish no figure. Make a test call to your own phone before you
            decide: it is the only measurement that is about your callers.
          </p>
        </Band>
      </Chapter>

      <TeluguBand id="telugu" copy={TELUGU} />
      <WorkedMonthBand card={card} />
      <DialRulesBand />
      <NextReads
        links={[
          { href: "/jobs/receptionist", title: "Answering your phone", body: "The agent on your own line." },
          { href: "/business-types", title: "Business types", body: "What an agent writes down for each kind of business." },
          { href: "/trust", title: "The rules on every dial", body: "What every call keeps to, and how." },
        ]}
      />
      <ClosingCta line="Hear it speak Telugu on your own phone" />
    </MarketingPage>
  );
}
