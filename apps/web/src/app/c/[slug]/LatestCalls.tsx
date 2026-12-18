"use client";

import Link from "next/link";

import { AgentName } from "@/components/console/agentMark";
import { ResultChip } from "@/components/console/resultChip";
import { Section, TEXT_ACTION } from "@/components/console/section";
import { MonoValue, ProblemNotice, Skeleton, formatDuration, formatINR, formatIST, formatPhone } from "@/components/ui";
import { EmptyState } from "@/components/console/emptyState";
import { EmptySketch } from "@/components/console/emptySketch";
import { LiveDot } from "@/components/console/liveCalls";
import { useEnterClass } from "@/components/live/arrivals";
import type { CallSummary } from "@/lib/api/client";
import { usePrefetchCall, type useCalls } from "@/lib/api/hooks";
import { useClientRealm } from "@/lib/api/session";
import { callRowLine, callTitle } from "@/lib/callReview";
import { useReadAhead, type ReadAheadProps } from "@/lib/readAhead";
import { callResult } from "@/lib/resultTone";

import { FollowUpMark, NeedsYouMark, TestCallTag, callAt, isLive } from "./calls/callColumns";

/**
 * The six most recent calls — the fastest route from "somebody rang" to ringing them
 * back, which is why the number is printed in full (D-436).
 *
 * A list of two-line rows rather than the call log's table: the summary, the cost and the marks
 * would not fit one line of a panel this wide. Who called takes what the agent, the result and
 * the time leave, wrapping instead of being cut, and those three line up down the list (one grid,
 * shared by every row). Where the panel is narrow the same nodes stack into a phone's row.
 */
export function LatestCalls({
  recent,
  allHref,
  callHref,
  headingLevel = 2,
}: {
  recent: ReturnType<typeof useCalls>;
  allHref: string;
  callHref: (id: string) => string;
  /** 3 where it sits under a tab whose own heading is the h2 (an agent's Overview). */
  headingLevel?: 2 | 3;
}) {
  const { session } = useClientRealm();
  const readAhead = useReadAhead(usePrefetchCall(session));
  const enter = useEnterClass(recent.data ? recent.data.map((call) => call.id) : null);
  return (
    <Section
      panel
      title="Latest calls"
      headingLevel={headingLevel}
      action={
        <Link href={allHref} className={TEXT_ACTION}>
          View all
        </Link>
      }
    >
      {/* A poll that failed after the rows arrived: they stay (they were true when read)
          and this says they may be behind. */}
      {recent.error && recent.data ? (
        <div className="mb-4">
          <ProblemNotice error={recent.error} onRetry={() => void recent.refetch()} />
        </div>
      ) : null}
      {recent.isLoading ? (
        <Skeleton rows={5} />
      ) : !recent.data ? (
        /* Both non-answers — a refusal and a paused (offline) query — are this arm, so
           "No calls yet" is only ever printed over a list the server sent (§52). */
        <ProblemNotice
          error={recent.error ?? new Error("The latest calls did not load.")}
          onRetry={() => void recent.refetch()}
        />
      ) : !recent.data.length ? (
        <EmptyState
          illustration={<EmptySketch kind="calls" />}
          message="No calls yet."
          hint="Calls show here a few minutes after they end."
        />
      ) : (
        <div className="@container">
          <ol
            aria-label="Latest calls"
            className="divide-y divide-line @xl:grid @xl:grid-cols-[minmax(0,1fr)_fit-content(9rem)_fit-content(11rem)_auto] @xl:gap-x-5"
          >
            {recent.data.map((call) => (
              <CallRow
                key={call.id}
                call={call}
                href={callHref(call.id)}
                readAhead={readAhead}
                className={enter(call.id)}
              />
            ))}
          </ol>
        </div>
      )}
    </Section>
  );
}

/*
 * One grid, placed twice. Every fact is ONE node in reading order, so a screen reader and a test
 * meet each once; only its cell moves.
 *
 *   narrow  | who ................ when |     wide | who     | agent     | result    | when      |
 *           | summary, up to two lines  |          | summary | direction | needs you | len · ₹   |
 *           | result, marks ... len · ₹ |
 *           | agent, direction          |
 *
 * Wide, the summary is one line and its tooltip holds the rest; a phone has no hover, so there
 * it wraps to two. The whole sentence, and what the call captured, live on the call's page.
 */
const ROW =
  "relative isolate grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1.5 py-3 first:pt-0 last:pb-0 before:pointer-events-none before:absolute before:-inset-x-3 before:inset-y-0 before:z-below before:rounded-md before:transition-colors before:duration-(--duration-fast) hover:before:bg-ink/[0.03] @xl:col-span-full @xl:grid-cols-subgrid @xl:gap-x-5 @xl:gap-y-0.5";
const WHO = "col-start-1 row-start-1 min-w-0";
// No `block` anywhere here: a later `display: block` undoes the clamp's `-webkit-box` and the
// summary runs on past its lines.
const HEADLINE = "col-span-2 row-start-2 min-w-0 line-clamp-2 @xl:col-span-1 @xl:col-start-1 @xl:row-start-2 @xl:line-clamp-1";
// Narrow, the pairs share a line; wide, each wrapper dissolves and its two parts take a cell each.
const AGENT = "col-span-2 row-start-4 flex min-w-0 flex-wrap items-center gap-x-2 @xl:contents";
const AGENT_NAME = "min-w-0 @xl:col-start-2 @xl:row-start-1";
const DIRECTION = "@xl:col-start-2 @xl:row-start-2";
const OUTCOME = "col-start-1 row-start-3 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 @xl:contents";
const OUTCOME_WORDS = "@xl:col-start-3 @xl:row-start-1 @xl:justify-self-start";
const MARKS = "@xl:col-start-3 @xl:row-start-2";
const WHEN = "col-start-2 row-start-1 text-right @max-xl:self-start @xl:col-start-4";
const MEASURES = "col-start-2 row-start-3 text-right @xl:col-start-4 @xl:row-start-2";

function CallRow({
  call,
  href,
  readAhead,
  className,
}: {
  call: CallSummary;
  href: string;
  readAhead: (id: string) => ReadAheadProps;
  className: string;
}) {
  const line = callRowLine(call);
  const { words, family } = callResult(call);
  const live = isLive(call);
  const named = Boolean(call.lead_name?.trim());
  const hasCost = call.credits_used_inr !== null && call.credits_used_inr !== undefined;
  return (
    <li className={`${ROW} ${className}`}>
      <div className={`${WHO} flex flex-wrap items-center gap-x-2 gap-y-0.5`}>
        <span className="min-w-0 break-words">
          {/* In the line of text, so the dot stays with a name that wraps. */}
          {live && (
            <span className="mr-2 inline-flex align-middle">
              <LiveDot />
            </span>
          )}
          {/* The row's one link, stretched over the whole row; its id is the call's, never
              the number (hard rule 6). */}
          <Link
            href={href}
            {...readAhead(call.id)}
            className="rounded-sm text-body font-semibold text-ink after:absolute after:inset-0 after:rounded-md after:content-[''] focus-visible:outline-none focus-visible:after:ring-2 focus-visible:after:ring-inset focus-visible:after:ring-brand"
          >
            {callTitle(call)}
          </Link>
        </span>
        {named && call.caller_e164 && (
          <MonoValue className="hidden whitespace-nowrap text-meta tabular-nums text-ink-faint @xl:inline">
            {formatPhone(call.caller_e164)}
          </MonoValue>
        )}
        {call.test_call && <TestCallTag />}
      </div>
      <p
        title={line.text}
        className={`${HEADLINE} text-meta ${line.pending ? "italic text-ink-faint" : "text-ink-muted"}`}
      >
        {line.text}
      </p>
      <div className={AGENT}>
        {call.agent_name ? (
          <span className={`${AGENT_NAME} text-body text-ink`}>
            <AgentName id={call.agent_id} name={call.agent_name} />
          </span>
        ) : null}
        <span className={`${DIRECTION} text-meta text-ink-muted`}>{call.direction === "outbound" ? "Outgoing" : "Incoming"}</span>
      </div>
      <div className={OUTCOME}>
        <span className={OUTCOME_WORDS}>
          {/* A call on the line has no result yet: its words stay plain beside the live dot. */}
          {live ? <span className="text-meta font-semibold text-brand-strong">{words}</span> : <ResultChip family={family} className="whitespace-normal!">{words}</ResultChip>}
        </span>
        <span className={`${MARKS} inline-flex items-center gap-x-2 whitespace-nowrap empty:hidden`}>
          <NeedsYouMark call={call} />
          <FollowUpMark state={call.follow_up_state} />
        </span>
      </div>
      <p className={`${WHEN} whitespace-nowrap text-meta tabular-nums text-ink-muted`}>{formatIST(callAt(call))}</p>
      <p className={`${MEASURES} whitespace-nowrap text-meta tabular-nums text-ink-muted`}>
        <span className="sr-only">Length </span>
        {formatDuration(call.duration_s)}
        {hasCost ? (
          <>
            <span aria-hidden> · </span>
            <span className="sr-only">Cost </span>
            <span>{call.credits_used_inr ? formatINR(call.credits_used_inr) : "—"}</span>
          </>
        ) : null}
      </p>
    </li>
  );
}
