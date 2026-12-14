"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import { ActionRow, ActionRows } from "@/components/console/actionRow";
import { AgentMark } from "@/components/console/agentMark";
import { LIVE_STATUS, LiveDot } from "@/components/console/liveCalls";
import { Panel } from "@/components/console/panel";
import { ResultChip } from "@/components/console/resultChip";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { MonoValue, ProblemNotice, Skeleton, formatIST, formatPhone } from "@/components/ui";
import { callTitle } from "@/lib/callReview";
import { useBookedOneCalls, useRecentOneCalls } from "@/lib/api/oneCall";
import { useClientRealm } from "@/lib/api/session";
import { callResult } from "@/lib/resultTone";

/** The calls booked for later that have not rung, or null when there are none to show. */
export function useBookedPanel(): ReactNode {
  const { session, href } = useClientRealm();
  const booked = useBookedOneCalls(session);
  return booked.data && booked.data.length > 0 ? (
    <section aria-label="Booked for later">
      <Section
        panel
        title="Booked for later"
        action={
          <Link href={href(`/c/${session.orgSlug}/callbacks`)} className={TEXT_ACTION}>
            Move or cancel
          </Link>
        }
      >
        <ul className="divide-y divide-line">
          {booked.data.map((row) => (
            <li key={row.id} className="flex items-start justify-between gap-3 py-3 first:pt-0 last:pb-0">
              <div className="min-w-0">
                <MonoValue className="block text-body tabular-nums text-ink">{formatPhone(row.phone_e164)}</MonoValue>
                {row.note ? <p className="text-meta text-ink-muted [overflow-wrap:anywhere]">{row.note}</p> : null}
              </div>
              <ResultChip family="callback" className="shrink-0 tabular-nums">
                {formatIST(row.requested_at)}
              </ResultChip>
            </li>
          ))}
        </ul>
      </Section>
    </section>
  ) : booked.error != null ? (
    <Panel>
      <ProblemNotice what="Your booked calls did not load." error={booked.error} onRetry={() => void booked.refetch()} />
    </Panel>
  ) : null;
}

/**
 * The one-off calls people placed, newest first. Loading, failure and empty are three different
 * states, and "none yet" is said only from rows the server sent.
 */
export function RecentOneCalls() {
  const { session, href } = useClientRealm();
  const recent = useRecentOneCalls(session);

  return (
    <section aria-label="Recent calls you made">
      <Section panel title="Recent calls you made">
        {recent.isLoading ? (
          <Skeleton rows={3} label="Loading recent calls" />
        ) : recent.error != null ? (
          <ProblemNotice what="Your recent calls did not load." error={recent.error} onRetry={() => void recent.refetch()} />
        ) : !recent.data || recent.data.length === 0 ? (
          <p className="text-body text-ink-muted">No calls made from here yet. They show here as they happen.</p>
        ) : (
          <ActionRows>
            {recent.data.map((call) => {
              const outcome = callResult(call);
              return (
                <ActionRow
                  key={call.id}
                  to={href(`/c/${session.orgSlug}/calls/${call.id}`)}
                  lead={<AgentMark id={call.agent_id} name={call.agent_name} size="lg" />}
                  title={callTitle(call)}
                  status={
                    call.status === LIVE_STATUS ? (
                      <span className="inline-flex items-center gap-1.5 text-meta text-brand-strong">
                        <LiveDot />
                        {outcome.words}
                      </span>
                    ) : (
                      <ResultChip family={outcome.family}>{outcome.words}</ResultChip>
                    )
                  }
                  detail={[call.agent_name, formatIST(call.started_at ?? call.created_at)].filter(Boolean).join(" · ")}
                />
              );
            })}
          </ActionRows>
        )}
      </Section>
    </section>
  );
}
