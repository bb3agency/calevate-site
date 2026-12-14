"use client";

/**
 * THE BRIEF CARD ON HOME (W12.1, W12.2). While no agent is live it is the dashboard's
 * first block: the first card's question ("What should your agent do?", lane 1's
 * `BRIEF_TITLE`) and the jobs this business may give, up to six, to pick from. Once one
 * agent is live it folds to a single "Give an agent a new job" row under the results, with
 * the jobs behind a tap. Never drawn
 * for a role that cannot create agents (the dashboard decides).
 *
 * With no agent yet a job starts the first agent with that job picked; afterwards it opens
 * the screen that sets the job up (`lib/jobStarters.ts`).
 */

import Link from "next/link";
import { useRouter } from "next/navigation";

import { FoldPanel } from "@/components/console/foldPanel";
import { Section } from "@/components/console/section";
import type { Session } from "@/lib/api/client";
import { useBusinessCopy } from "@/lib/api/businessCopy";
import { capabilitiesOf } from "@/lib/businessCapabilities";
import { holdCardPick } from "@/lib/firstAgent";
import { jobStarters, type JobStarter } from "@/lib/jobStarters";

import { BRIEF_TITLE } from "./agents/first/BriefStep";

export const NEW_JOB_TITLE = "Give an agent a new job";

export function JobStartersCard({
  session,
  slug,
  href,
  folded,
  firstAgent,
}: {
  session: Session;
  slug: string;
  href: (path: string) => string;
  /** One agent is live: a row under the results rather than the page's first block. */
  folded: boolean;
  /** No agent yet: a job starts the first one. */
  firstAgent: boolean;
}) {
  const copy = useBusinessCopy(session).data;
  const starters = jobStarters(copy?.placeholders, capabilitiesOf(copy));

  if (folded) {
    return (
      <FoldPanel title={NEW_JOB_TITLE} defaultOpen={false}>
        <StarterGrid starters={starters} slug={slug} href={href} firstAgent={firstAgent} />
      </FoldPanel>
    );
  }
  return (
    <Section panel title={BRIEF_TITLE} description="Pick a job to start.">
      <StarterGrid starters={starters} slug={slug} href={href} firstAgent={firstAgent} />
    </Section>
  );
}

function StarterGrid({
  starters,
  slug,
  href,
  firstAgent,
}: {
  starters: readonly JobStarter[];
  slug: string;
  href: (path: string) => string;
  firstAgent: boolean;
}) {
  const router = useRouter();
  return (
    <div className="@container">
      <ul className="grid grid-cols-1 gap-2 @lg:grid-cols-2 @3xl:grid-cols-3">
        {starters.map((starter) => {
          const Icon = starter.icon;
          const body = (
            <>
              <Icon aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-ink-faint" />
              <span className="min-w-0">
                <span className="block text-body font-semibold text-ink">{starter.title}</span>
                <span className="block text-meta text-ink-muted">{starter.line}</span>
              </span>
            </>
          );
          const card =
            "press flex h-full w-full items-start gap-3 rounded-lg border border-line px-3 py-2.5 text-left transition-colors duration-(--duration-fast) hover:bg-ink/[0.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand touch:min-h-11";
          return (
            <li key={starter.key}>
              {firstAgent ? (
                <button
                  type="button"
                  className={card}
                  onClick={() => {
                    holdCardPick(slug, { job: starter.firstJob });
                    router.push(href("/agents/first"));
                  }}
                >
                  {body}
                </button>
              ) : (
                <Link href={href(starter.path)} className={card}>
                  {body}
                </Link>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

