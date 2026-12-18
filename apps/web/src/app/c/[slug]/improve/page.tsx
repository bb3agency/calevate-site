"use client";

import { use } from "react";

import { CompareCard } from "@/components/improve/account/CompareCard";
import { ContactHealthCard } from "@/components/improve/account/ContactHealthCard";
import { CostPerResultCard } from "@/components/improve/account/CostPerResultCard";
import { FollowUpsCard } from "@/components/improve/account/FollowUpsCard";
import { KnowledgeGapsCard } from "@/components/improve/account/KnowledgeGapsCard";
import { MistakePatternsCard } from "@/components/improve/account/MistakePatternsCard";
import { NumberHealthCard } from "@/components/improve/account/NumberHealthCard";
import { PipFixesCard } from "@/components/improve/account/PipFixesCard";
import { WeeklySummaryCard } from "@/components/improve/account/WeeklySummaryCard";
import { percent } from "@/components/improve/ImproveCard";
import { PageTop } from "@/components/console/pageTop";
import { InOrder, PageColumns, PageStack, Panel } from "@/components/console/panel";
import { RestrictionNote, formatINR } from "@/components/ui";
import { useAccountImprove } from "@/lib/api/accountImprove";
import { useMe } from "@/lib/api/hooks";
import { useClientRealm } from "@/lib/api/session";

/**
 * `/c/{slug}/improve` (founder, 24 Nov 2026): what would make results better across every
 * campaign and line, or belongs to the account. Needs attention is the other half: what is
 * broken or blocked. Each card shows a pattern and links down to the campaign or line whose
 * own Improve holds the control; nothing here copies one.
 *
 * The week and the comparison that names what works lead; beside them what is waiting on the
 * owner: people to ring back, a number fewer people answer, questions to teach. The patterns, the
 * cost and the feed of changes follow. On a phone the people waiting come straight after the week.
 */
export default function ImprovePage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = use(params);
  const { session } = useClientRealm();
  const me = useMe(session);
  const refused = me.data !== undefined && !me.data.permissions.includes("leads:read");
  if (refused) {
    return (
      <Panel>
        <RestrictionNote reason="Your role cannot see how your campaigns are doing." />
      </Panel>
    );
  }
  return (
    <>
      <ImproveTop />
      <PageStack>
        <PageColumns
          mixed
          side={
            <>
              <InOrder place={2}>
                <FollowUpsCard slug={slug} />
              </InOrder>
              <InOrder place={4}>
                <NumberHealthCard slug={slug} />
              </InOrder>
              <InOrder place={5}>
                <KnowledgeGapsCard slug={slug} />
              </InOrder>
              <InOrder place={8}>
                <ContactHealthCard slug={slug} />
              </InOrder>
            </>
          }
        >
          <InOrder place={1}>
            <WeeklySummaryCard />
          </InOrder>
          <InOrder place={3}>
            <CompareCard slug={slug} />
          </InOrder>
          <InOrder place={6}>
            <MistakePatternsCard slug={slug} />
          </InOrder>
          <InOrder place={7}>
            <CostPerResultCard />
          </InOrder>
          <InOrder place={9}>
            <PipFixesCard slug={slug} />
          </InOrder>
        </PageColumns>
      </PageStack>
    </>
  );
}

/** What a result costs and which campaign does best, from the read the cards share. */
function ImproveTop() {
  const { session } = useClientRealm();
  const read = useAccountImprove(session);
  const compare = read.data?.compare;
  const best = compare?.holders.find((holder) => holder.id === compare.best_id);
  const perGoal = compare?.total_cost_per_goal_inr ?? null;
  return (
    <PageTop
      summaryPending={read.isLoading}
      summary={
        read.isLoading ? undefined : (
          <>
            {perGoal !== null ? (
              <>
                <b>{formatINR(perGoal)} per goal</b> in the last {read.data?.window_days} days.{" "}
              </>
            ) : null}
            {best && best.goal_rate !== null ? (
              <>
                Best: {best.name}, <b>{percent(best.goal_rate)}</b> reach the goal.{" "}
              </>
            ) : null}
            What would make your results better, across all your campaigns and lines.
          </>
        )
      }
    />
  );
}
