import type { Metadata } from "next";

import { Band, Chapter, HOME } from "@/components/marketing/home/band";
import {
  DialRulesBand,
  NextReads,
  TeluguBand,
  WorkedMonthBand,
} from "@/components/marketing/estate/blocks";
import { ClosingCta, MarketingPage } from "@/components/marketing/pageShell";
import { PageHero } from "@/components/marketing/why/pageHero";
import { fetchPublicRateCard } from "@/lib/api/rateCard";
import { BUSINESS_TYPE_COPY, CORE_FIELDS } from "@/lib/marketing/businessTypes";
import { publicPageMetadata } from "@/lib/seo/metadata";

/**
 * `/business-types` — the kinds of business signup offers, and what an agent for each
 * writes down (master plan W11.3, D-1056). One page for all of them, for the reason
 * `lib/marketing/businessTypes.ts` gives; no copy names a count, because the list is data.
 * Telugu section: the founder's to write.
 */
export const metadata: Metadata = publicPageMetadata({
  path: "/business-types",
  title: "Business types — WHYB Voice",
  description:
    "The kinds of business you can choose at signup, and the details an agent for " +
    "each one writes down from every call before you change a thing.",
});

export default async function BusinessTypesPage() {
  const card = await fetchPublicRateCard();
  return (
    <MarketingPage>
      <PageHero
        label="Business types"
        title="Choose your kind of business"
        lede="At signup you pick the one closest to yours. It decides what your agent writes down from each call until you change it."
      />

      <Chapter tone="app">
        <Band
          id="types"
          eyebrow="Every type"
          title="What each one writes down"
          lede={`Every lead also carries: ${CORE_FIELDS.join(", ").toLowerCase()}. What callers ring about is an example.`}
        >
          <div className={`${HOME.contentGap} grid ${HOME.itemGap} md:grid-cols-2`}>
            {BUSINESS_TYPE_COPY.map((type) => (
              <section
                key={type.key}
                id={`type-${type.key}`}
                aria-labelledby={`type-${type.key}-title`}
                className={`${HOME.panel} scroll-mt-20`}
              >
                <h3 id={`type-${type.key}-title`} className={`${HOME.itemTitle} font-semibold text-ink`}>
                  {type.label}
                </h3>
                <p className={`mt-2 text-pretty text-ink-muted ${HOME.bodySm}`}>{type.calls}</p>
                {type.fields.length > 0 ? (
                  <ul aria-label={`What an agent for ${type.label.toLowerCase()} writes down`} className="mt-4 flex flex-wrap gap-2">
                    {type.fields.map((field) => (
                      <li
                        key={field}
                        className="rounded-full bg-surface-muted px-3 py-1.5 text-base font-medium text-ink"
                      >
                        {field}
                      </li>
                    ))}
                  </ul>
                ) : null}
                {type.note ? (
                  <p className={`mt-4 text-pretty text-ink ${HOME.bodySm}`}>{type.note}</p>
                ) : null}
              </section>
            ))}
          </div>
        </Band>
      </Chapter>

      <WorkedMonthBand card={card} />
      <DialRulesBand />
      <TeluguBand id="telugu" copy={null} />
      <NextReads
        links={[
          { href: "/industries", title: "Four trades, in depth", body: "What a call looks like for a clinic, a property office, an insurer and a coaching centre." },
          { href: "/jobs/receptionist", title: "Answering your phone", body: "The agent on your own line, every hour you choose." },
          { href: "/telugu", title: "Calls in Telugu", body: "What an agent does in the language it leads with." },
        ]}
      />
      <ClosingCta line="Pick your kind of business and hear your agent" />
    </MarketingPage>
  );
}
