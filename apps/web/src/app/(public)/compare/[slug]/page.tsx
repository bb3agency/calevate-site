import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";

import { Band, Chapter, HOME } from "@/components/marketing/home/band";
import { DialRulesBand, WorkedMonthBand } from "@/components/marketing/estate/blocks";
import { ClosingCta, INLINE_LINK, MarketingPage } from "@/components/marketing/pageShell";
import { PageHero } from "@/components/marketing/why/pageHero";
import { ScrollRegion } from "@/components/ui";
import { fetchPublicRateCard } from "@/lib/api/rateCard";
import { COMPARE_COPY, RECHECK_BY, WRITTEN_ON, type ComparePageCopy } from "@/lib/marketing/compare";
import { publicPageMetadata } from "@/lib/seo/metadata";
import { COMPARE_PAGES_PUBLISHED } from "@/lib/site";

/**
 * `/compare/<slug>` — the three compare pages (master plan W11.2, D-1056), HELD BACK.
 *
 * Only the three slugs `generateStaticParams` names exist; any other is a 404.
 * While `COMPARE_PAGES_PUBLISHED` is false a production build answers 404 and every render
 * is `noindex`; a development build renders them with a banner so counsel can read them
 * (gate K-3). They are out of the sitemap and the navigation through `lib/site.HELD_ROUTES`.
 * `lib/marketing/compare.ts` holds the copy rules.
 */
export function generateStaticParams(): { slug: string }[] {
  return COMPARE_COPY.map((page) => ({ slug: page.slug }));
}

function copyFor(slug: string): ComparePageCopy | undefined {
  return COMPARE_COPY.find((page) => page.slug === slug);
}

/** Held pages are never shown by a production build; a development build shows a draft. */
function comparePagesVisible(): boolean {
  return COMPARE_PAGES_PUBLISHED || process.env.NODE_ENV !== "production";
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ slug: string }>;
}): Promise<Metadata> {
  const page = copyFor((await params).slug);
  if (page === undefined) return { robots: { index: false, follow: false } };
  const base = publicPageMetadata({
    path: `/compare/${page.slug}`,
    title: `${page.title} — WHYB Voice`,
    description: page.description,
  });
  return COMPARE_PAGES_PUBLISHED ? base : { ...base, robots: { index: false, follow: false } };
}

export default async function ComparePage({ params }: { params: Promise<{ slug: string }> }) {
  const page = copyFor((await params).slug);
  if (page === undefined || !comparePagesVisible()) notFound();
  const card = await fetchPublicRateCard();
  return (
    <MarketingPage>
      {!COMPARE_PAGES_PUBLISHED ? (
        <p role="note" className="border-b border-warn-line bg-warn-soft px-5 py-3 text-center text-base font-semibold text-warn">
          Draft for review. Not published.
        </p>
      ) : null}
      <PageHero label={`Compared with ${page.against}`} title={page.heading} lede={page.lede} />

      <Chapter tone="app">
        <Band id="side-by-side" eyebrow="Side by side" title="What we do, and what to ask">
          <ScrollRegion
            label={`WHYB Voice beside ${page.against}`}
            className={`${HOME.contentGap} rounded-xl border border-line bg-surface`}
          >
            <table className="w-full min-w-[44rem] text-left text-base">
              <caption className="sr-only">
                WHYB Voice beside {page.against}: what WHYB Voice does, and the question to ask of the
                alternative.
              </caption>
              <thead className="bg-surface-muted text-sm text-ink-muted">
                <tr>
                  <th scope="col" className="px-4 py-3 font-semibold">
                    Topic
                  </th>
                  <th scope="col" className="px-4 py-3 font-semibold">
                    WHYB Voice
                  </th>
                  <th scope="col" className="px-4 py-3 font-semibold">
                    Ask of {page.against}
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">{/* a real table's own row lines, taste-skill-ignore */}
                {page.rows.map((row) => (
                  <tr key={row.topic}>
                    <th scope="row" className="px-4 py-4 align-top font-semibold text-ink">
                      {row.topic}
                    </th>
                    <td className="px-4 py-4 align-top text-pretty text-ink">
                      {row.us}
                      {row.source ? (
                        <>
                          {" "}
                          <Link href={row.source.href} className={INLINE_LINK}>
                            {row.source.label}
                          </Link>
                        </>
                      ) : null}
                    </td>
                    <td className="px-4 py-4 align-top text-pretty text-ink-muted">{row.ask}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </ScrollRegion>
          <p className={`mt-6 max-w-3xl text-pretty text-ink-muted ${HOME.bodySm}`}>
            Written on {WRITTEN_ON}, to be checked again by {RECHECK_BY}. We state nothing here
            about what any alternative does or costs: those are your questions to ask it.
          </p>
        </Band>
      </Chapter>

      <Chapter tone="raised">
        <Band id="when-it-wins" eyebrow="When it is the better choice" title={`When ${page.against} wins`}>
          <ul className={`${HOME.contentGap} grid max-w-4xl gap-3`}>
            {page.whenItWins.map((line) => (
              <li key={line} className={`${HOME.panel} text-pretty text-ink ${HOME.bodySm}`}>
                {line}
              </li>
            ))}
          </ul>
        </Band>
      </Chapter>

      <WorkedMonthBand card={card} />
      <DialRulesBand />
      <ClosingCta line="Try it on your own calls before you choose" />
    </MarketingPage>
  );
}
