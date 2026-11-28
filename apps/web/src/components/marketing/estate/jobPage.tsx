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
import { JOBS, type JobCopy } from "@/lib/marketing/jobs";
import { publicPageMetadata } from "@/lib/seo/metadata";
import { JOB_PAGES } from "@/lib/site";

/** The copy for one job page; a slug with none is a build error, not an empty page. */
export function jobCopy(slug: string): JobCopy {
  const job = JOBS.find((candidate) => candidate.slug === slug);
  if (job === undefined) throw new Error(`no job page copy for ${slug}`);
  return job;
}

export function jobMetadata(slug: string): Metadata {
  const job = jobCopy(slug);
  return publicPageMetadata({ path: `/jobs/${slug}`, title: job.title, description: job.description });
}

/** One of the five job pages (master plan W11.3): how it runs, what you decide, a month priced. */
export async function JobPage({ slug }: { slug: string }) {
  const job = jobCopy(slug);
  const label = JOB_PAGES.find((page) => page.slug === slug)?.label ?? job.heading;
  const card = await fetchPublicRateCard();
  const others = JOB_PAGES.filter((page) => page.slug !== slug);
  return (
    <MarketingPage>
      <PageHero label={label} title={job.heading} lede={job.lede} />

      <Chapter tone="app">
        <Band id="how-it-runs" eyebrow="How it runs" title="What happens, in order">
          <ol className={`${HOME.contentGap} grid ${HOME.itemGap} md:grid-cols-3`}>
            {job.runs.map((step) => (
              <li key={step.title} className={HOME.panel}>
                <h3 className={`${HOME.itemTitle} font-semibold text-balance text-ink`}>{step.title}</h3>
                <p className={`mt-2 text-pretty text-ink-muted ${HOME.bodySm}`}>{step.body}</p>
              </li>
            ))}
          </ol>
        </Band>
      </Chapter>

      <Chapter tone="raised">
        <Band id="yours" eyebrow="What you decide" title="Yours to set, and change">
          <ul className={`${HOME.contentGap} grid max-w-4xl gap-3 sm:grid-cols-2`}>
            {job.yours.map((line) => (
              <li key={line} className={`${HOME.panel} text-pretty text-ink ${HOME.bodySm}`}>
                {line}
              </li>
            ))}
          </ul>
        </Band>
      </Chapter>

      <WorkedMonthBand card={card} />
      <DialRulesBand />
      <TeluguBand id="telugu" copy={job.telugu} />
      <NextReads
        links={others.map((page) => ({
          href: `/jobs/${page.slug}`,
          title: page.label,
          body: jobCopy(page.slug).lede,
        }))}
      />
      <ClosingCta line="Set it up and hear it on your own phone" />
    </MarketingPage>
  );
}
