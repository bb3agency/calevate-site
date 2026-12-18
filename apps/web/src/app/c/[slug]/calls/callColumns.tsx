"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { CircleAlert, CircleCheck } from "lucide-react";

import { HoverCard } from "@/components/arc/hover-card";

import { MonoValue, formatDuration, formatIST, formatPhone } from "@/components/ui";
import { AgentName } from "@/components/console/agentMark";
import type { DataColumn } from "@/components/console/dataTable";
import { LIVE_STATUS, LiveDot } from "@/components/console/liveCalls";
import { ResultChip } from "@/components/console/resultChip";
import { NOTICE_DOT } from "@/components/console/statusPill";
import type { CallSummary } from "@/lib/api/client";
import type { ReadAheadProps } from "@/lib/readAhead";
import { type OutcomeKind, callOutcome, callRowLine, callTitle, callbackOverdue } from "@/lib/callReview";
import { callResult } from "@/lib/resultTone";

import { type CallSource, CallSourceLabel, callSource } from "./callSource";
import { type LiveView, type LogCall, LiveLength, LiveMark, LiveSheen, liveLine, liveWords } from "./liveRows";

export function isLive(call: Pick<CallSummary, "status">): boolean {
  return call.status === LIVE_STATUS;
}

/** The live reading the call log laid over this row (`liveRows.withLive`); none elsewhere. */
export function liveOf(call: CallSummary): LiveView | null {
  return isLogCall(call) ? (call.live ?? null) : null;
}

/** Whether the row opens the call's own page; false while that page has nothing to show. */
function opensOf(call: CallSummary): boolean {
  return isLogCall(call) ? (call.opens ?? true) : true;
}

function isLogCall(call: CallSummary): call is LogCall {
  return "live" in call || "opens" in call;
}

/** When the call happened: when it connected, else when it was placed or arrived. */
export function callAt(call: Pick<CallSummary, "started_at" | "created_at">): string | null {
  return call.started_at ?? call.created_at ?? null;
}

function wayWord(call: Pick<CallSummary, "direction">): string {
  return call.direction === "outbound" ? "Outgoing" : "Incoming";
}

/** A live row's outcome: what is happening on the line, in words. It is no result yet, so no chip. */
export function LiveResult({ live }: { live: LiveView }) {
  return (
    <span className={`whitespace-nowrap text-meta ${live.state === "live" ? "font-semibold text-brand-strong" : "text-ink-muted"}`}>
      {liveWords(live)}
    </span>
  );
}

/**
 * The mark for each kind of ending: one colour per kind, none shared, so the colour alone
 * tells two outcomes apart. Green is a lead ready to act, as the founder asked; the other
 * kinds take the charts' categorical series, which is validated as one set (at least 3:1 on
 * the surface, adjacent slots apart for colour-blind readers, `globals.css`), and red is
 * the console's own "stopped". Grey is the faint ink rather than the chart's pale slate,
 * which is 1.5:1 on white and vanishes at 6px.
 *
 * Every dot clears WCAG 1.4.11's 3:1 on both surfaces in both palettes
 * (`tests/outcomeColours.test.ts`). The words beside it carry the meaning; the colour is for
 * the scan down the list.
 */
export const OUTCOME_DOT: Record<OutcomeKind, string> = {
  hot: NOTICE_DOT.ok,
  interested: "bg-series-2",
  call_back: "bg-series-4",
  transferred: "bg-series-5",
  neutral: "bg-ink-faint",
  hung_up_early: "bg-series-6",
  said_no: "bg-series-3",
  not_connected: NOTICE_DOT.stop,
};

type OutcomeCall = Pick<
  CallSummary,
  "status" | "outcome_tag" | "summary_state" | "business_outcome" | "business_outcome_label" | "business_outcome_lead_status"
>;

/** The kind-of-ending dot alone, for a line that already says the outcome in words. */
export function OutcomeDot({ kind }: { kind: OutcomeKind }) {
  return <span aria-hidden data-kind={kind} className={`size-1.5 shrink-0 rounded-full ${OUTCOME_DOT[kind]}`} />;
}

/**
 * How a call ended: its words on the soft ground of their result (`lib/resultTone`). Urgency is
 * said once, by `NeedsYouMark`, never by the outcome.
 */
export function CallResult({ call }: { call: OutcomeCall }) {
  const { words, family } = callResult(call);
  return (
    <ResultChip family={family} className="whitespace-normal!">
      {words}
    </ResultChip>
  );
}

/**
 * The request for a person, said beside the outcome rather than in its place: the server's
 * "needs you", or a booked call back that is now late. A person's own mark on the call
 * (`FollowUpMark`) is the later word, so once someone has marked it the server's "needs
 * you" is not repeated; a late call back is still said, because the mark does not ring
 * anyone.
 */
export function NeedsYouMark({
  call,
}: {
  call: Pick<CallSummary, "outcome_tag" | "callback" | "follow_up_state">;
}) {
  const overdue = callbackOverdue(call.callback);
  const asked = call.outcome_tag === "needs_you" && !call.follow_up_state;
  if (!overdue && !asked) return null;
  return (
    <span className="inline-flex items-center gap-1 whitespace-nowrap text-meta font-medium text-warn">
      <CircleAlert aria-hidden className="h-3.5 w-3.5 shrink-0" />
      {overdue ? "Call back overdue" : "Needs you"}
    </span>
  );
}

/**
 * A PERSON'S MARK on the call (D-869), said apart from how the call ended: the outcome is
 * what happened on the line, the mark is what the team decided about it afterwards.
 */
export function FollowUpMark({ state }: { state: string | null | undefined }) {
  if (state === "resolved") {
    return (
      <span className="inline-flex items-center gap-1 whitespace-nowrap text-meta text-ink-muted">
        <CircleCheck aria-hidden className="h-3.5 w-3.5 shrink-0 text-brand-strong" />
        Marked done
      </span>
    );
  }
  if (state === "needs_you") {
    return (
      <span className="inline-flex items-center gap-1 whitespace-nowrap text-meta font-medium text-warn">
        <CircleAlert aria-hidden className="h-3.5 w-3.5 shrink-0" />
        Marked: needs you
      </span>
    );
  }
  return null;
}

/**
 * What a resting pointer sees of a call before opening it. Read-only, and every fact here
 * is also on the call's own screen: a preview is never the only place something is said.
 */
export function CallPreview({ call }: { call: CallSummary }) {
  const line = callRowLine(call);
  const chips = call.captured_preview ?? [];
  return (
    <div className="space-y-2">
      <div>
        <p className="font-semibold text-ink">{callTitle(call)}</p>
        {call.lead_name?.trim() && call.caller_e164 ? (
          <p className="text-ink-muted"><MonoValue className="tabular-nums">{formatPhone(call.caller_e164)}</MonoValue></p>
        ) : null}
      </div>
      <p className={line.pending ? "italic text-ink-faint" : "text-ink"}>{line.text}</p>
      {chips.length > 0 ? (
        <dl className="space-y-0.5">
          {chips.map((chip) => (
            <div key={chip.label} className="flex gap-1.5">
              <dt className="shrink-0 text-ink-muted">{chip.label}:</dt>
              <dd className="min-w-0 break-words">{chip.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      <p className="text-ink-muted">
        {[wayWord(call), call.agent_name ?? null, formatIST(call.started_at)]
          .filter(Boolean)
          .join(" · ")}
      </p>
      <FollowUpMark state={call.follow_up_state} />
    </div>
  );
}

/** A free-trial test call, said once beside the caller so it is never mistaken for a lead. */
export function TestCallTag() {
  return (
    <span className="shrink-0 whitespace-nowrap text-meta text-ink-muted">
      Test call
    </span>
  );
}

/**
 * The columns of the call log.
 *
 * The row says WHO (the lead's name, or the number when there is none), WHAT the call was
 * about (the one-line headline written after the call, never the last thing said), which AGENT
 * and which WAY, how it ENDED, how LONG and WHEN. The number is printed in full (D-436) and is
 * never in an `href`; the row's one link carries the call id. With less room the agent and the
 * way move under the headline, and below `md` the result, length and time do too, so a row never
 * scrolls sideways.
 */
export function callColumns({
  callHref,
  readAhead,
  menu,
  sourceHref,
}: {
  callHref: (id: string) => string;
  /** Reads a call's page ahead from its row (`useReadAhead`). */
  readAhead?: (id: string) => ReadAheadProps;
  /** The row's ⋯ menu (the call log's follow-up actions), as a last column. */
  menu?: (call: CallSummary) => ReactNode;
  /** Where the campaign or Inbound line a call came from lives; with it, each row links there. */
  sourceHref?: (source: CallSource) => string;
}): DataColumn<CallSummary>[] {
  const caller: DataColumn<CallSummary> = {
    id: "caller",
    header: "Caller",
    className: "max-w-0 w-full",
    cell: (call) => {
      const live = liveOf(call);
      const running = live?.state === "live";
      const line = live ? { text: liveLine(live), pending: live.state === "unreported" } : callRowLine(call);
      const named = Boolean(call.lead_name?.trim());
      const source = sourceHref ? callSource(call) : null;
      const rowLink = !opensOf(call) ? (
        <span className="min-w-16 max-w-full font-semibold text-ink [overflow-wrap:anywhere]">{callTitle(call)}</span>
      ) : (
        <Link
          href={callHref(call.id)}
          {...readAhead?.(call.id)}
          className="min-w-16 max-w-full rounded-sm font-semibold text-ink [overflow-wrap:anywhere] after:absolute after:inset-0 after:content-[''] focus-visible:outline-none focus-visible:after:rounded-md focus-visible:after:ring-2 focus-visible:after:ring-inset focus-visible:after:ring-brand"
        >
          {callTitle(call)}
        </Link>
      );
      return (
        <div className="min-w-0">
          {running && <LiveSheen />}
          {/* The name keeps at least 4rem and wraps rather than cutting: with a zero minimum
              the table sized this column around the number and tags alone, and the name was
              crushed to one clipped letter; an ellipsis hid a number the owner rings back. */}
          <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
            {(live ? running : isLive(call)) && <LiveDot />}
            {!opensOf(call) ? (
              rowLink
            ) : (
              <HoverCard trigger={rowLink} label={`Preview of the call with ${callTitle(call)}`}>
                <CallPreview call={call} />
              </HoverCard>
            )}
            {named && call.caller_e164 && (
              <MonoValue className={`hidden whitespace-nowrap text-meta tabular-nums sm:inline ${running ? "text-ink-muted" : "text-ink-faint"}`}>
                {formatPhone(call.caller_e164)}
              </MonoValue>
            )}
            {running && <LiveMark />}
            {call.test_call && <TestCallTag />}
          </div>
          <p
            title={line.pending ? undefined : line.text}
            className={`mt-0.5 line-clamp-2 text-meta [overflow-wrap:anywhere] ${line.pending ? "italic text-ink-faint" : "text-ink-muted"}`}
          >
            {line.text}
          </p>
          {/* The agent and the way, until each has a column of its own. */}
          <p className="mt-1 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 text-meta text-ink-muted xl:hidden">
            {call.agent_name ? <AgentName id={call.agent_id} name={call.agent_name} /> : null}
            <span>{wayWord(call)}</span>
            {source && sourceHref && <CallSourceLabel source={source} href={sourceHref(source)} />}
          </p>
          <p className={`mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-meta md:hidden ${running ? "text-ink-muted" : "text-ink-faint"}`}>
            {live ? (
              <LiveResult live={live} />
            ) : (
              <>
                <CallResult call={call} />
                <NeedsYouMark call={call} />
                {call.follow_up_state ? (
                  <>
                    <span aria-hidden>·</span>
                    <FollowUpMark state={call.follow_up_state} />
                  </>
                ) : null}
              </>
            )}
            <span aria-hidden>·</span>
            <span className="tabular-nums">
              {live?.state === "live" ? <LiveLength startedAt={live.startedAt} /> : formatDuration(call.duration_s)}
            </span>
            <span aria-hidden>·</span>
            <span className="tabular-nums">{formatIST(callAt(call))}</span>
          </p>
        </div>
      );
    },
  };
  const agent: DataColumn<CallSummary> = {
    id: "agent",
    header: "Agent",
    hideBelow: "xl",
    cell: (call) =>
      // One line with the mark, the whole name on hover: a long name wrapped to three lines and
      // made every row as tall.
      call.agent_name ? (
        <span title={call.agent_name} className="block min-w-24 max-w-40">
          <AgentName id={call.agent_id} name={call.agent_name} className="[&>span:last-child]:truncate" />
        </span>
      ) : (
        <span className="text-ink-faint">—</span>
      ),
  };
  const way: DataColumn<CallSummary> = {
    id: "way",
    header: "Which way",
    hideBelow: "xl",
    cell: (call) => {
      const source = sourceHref ? callSource(call) : null;
      return (
        <span className="flex max-w-40 flex-col items-start text-meta text-ink-muted">
          {wayWord(call)}
          {source && sourceHref && <CallSourceLabel source={source} href={sourceHref(source)} />}
        </span>
      );
    },
  };
  const result: DataColumn<CallSummary> = {
    id: "status",
    header: "Outcome",
    // Room for two ordinary words on one line; a longer outcome of the business's own wraps.
    className: "min-w-44",
    hideBelow: "md",
    flash: (call) => {
      const live = liveOf(call);
      return `${live ? `${live.state}:${live.status}` : call.status}|${call.outcome_tag ?? ""}|${call.business_outcome_label ?? ""}|${call.business_outcome_lead_status ?? ""}|${call.callback?.status ?? ""}|${call.follow_up_state ?? ""}`;
    },
    sort: {
      value: (call) => {
        const live = liveOf(call);
        return live ? liveWords(live) : callOutcome(call).words;
      },
    },
    cell: (call) => {
      const live = liveOf(call);
      if (live) return <LiveResult live={live} />;
      return (
        <span className="flex flex-col items-start gap-0.5">
          <CallResult call={call} />
          <NeedsYouMark call={call} />
          <FollowUpMark state={call.follow_up_state} />
        </span>
      );
    },
  };
  const duration: DataColumn<CallSummary> = {
    id: "duration",
    header: "Length",
    align: "right",
    hideBelow: "md",
    flash: (call) => (call.duration_s === null ? null : String(call.duration_s)),
    sort: { value: (call) => call.duration_s, kind: "number", first: "desc" },
    cell: (call) => {
      const live = liveOf(call);
      return (
        <span className="whitespace-nowrap text-meta tabular-nums text-ink-muted">
          {live?.state === "live" ? <LiveLength startedAt={live.startedAt} /> : formatDuration(call.duration_s)}
        </span>
      );
    },
  };
  const started: DataColumn<CallSummary> = {
    id: "started",
    header: "When",
    align: "right",
    hideBelow: "md",
    sort: { value: (call) => callAt(call), kind: "time", first: "desc" },
    cell: (call) => (
        <span
        className="whitespace-nowrap text-meta tabular-nums text-ink-muted"
      >
        {formatIST(callAt(call))}
      </span>
    ),
  };
  const more: DataColumn<CallSummary>[] = menu
    ? [
        {
          id: "more",
          header: "More actions",
          renderHeader: () => null,
          className: "relative z-raised w-10 text-right",
          // Nothing to follow up while the call is still on the line.
          cell: (call) => (liveOf(call)?.state === "live" ? null : menu(call)),
        },
      ]
    : [];
  return [caller, agent, way, result, duration, started, ...more];
}
