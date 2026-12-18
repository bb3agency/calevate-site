"use client";

import type { ReactNode } from "react";

import { MonoValue, formatDuration, formatIST, formatPhone } from "@/components/ui";
import { CopyButton } from "@/components/interior/copy-button";
import { LiveDot } from "@/components/console/liveCalls";
import { AgentName } from "@/components/console/agentMark";
import { PageTop, type PageTopProps } from "@/components/console/pageTop";
import { ResultChip } from "@/components/console/resultChip";
import type { CallDetail } from "@/lib/api/client";
import { callTitle } from "@/lib/callReview";
import { callResult } from "@/lib/resultTone";

import { FollowUpMark, NeedsYouMark, TestCallTag, isLive } from "../callColumns";
import { type CallSource, CallSourceLabel, callSource } from "../callSource";

/**
 * WHO AND WHEN — the call's identity, and nothing else.
 *
 * The title is the lead's name when the call has one and the number otherwise. The
 * number is printed in full (D-436) and is TEXT, never an `href` (hard rule 6). How the
 * call ended is the verdict below, not a chip up here: one statement of the outcome on
 * the screen, in one place.
 */
export function CallHeader({
  detail,
  actions,
  sourceHref,
}: {
  detail: CallDetail;
  actions?: ReactNode;
  /** Where the campaign or Inbound line the call came from lives (D-1006). */
  sourceHref?: (source: CallSource) => string;
}) {
  const named = Boolean(detail.lead_name?.trim());
  const source = callSource(detail);
  const facts = [
    detail.direction === "outbound" ? "Outgoing" : "Incoming",
    formatIST(detail.started_at),
    detail.duration_s == null ? null : formatDuration(detail.duration_s),
    detail.agent_name ?? null,
  ].filter((fact): fact is string => Boolean(fact));
  return (
    <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
      <div className="min-w-0 flex-1 basis-64">
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
        {isLive(detail) && <LiveDot />}
        <p className={`min-w-0 break-words text-title text-ink ${named ? "" : "tabular-nums"}`}>
          {callTitle(detail)}
        </p>
        {!named && detail.caller_e164 && <CopyButton value={detail.caller_e164} label="Copy phone number" />}
        {detail.test_call && <TestCallTag />}
      </div>
      {named && detail.caller_e164 && (
        <p className="mt-1 flex items-center gap-1 text-meta tabular-nums text-ink-muted">
          <MonoValue>{formatPhone(detail.caller_e164)}</MonoValue>
          <CopyButton value={detail.caller_e164} label="Copy phone number" />
        </p>
      )}
      {/* Chips rather than a dotted sentence: each fact wraps whole, and a phone scans
          them without parsing separators. */}
      <ul aria-label="About this call" className="mt-1.5 flex flex-wrap items-center gap-1.5">
        {facts.map((fact) => (
          <li key={fact} className="min-w-0 rounded-md bg-surface-muted px-2 py-0.5 text-meta tabular-nums text-ink-muted [overflow-wrap:anywhere]">
            {fact}
          </li>
        ))}
        {source ? (
          <li className="flex min-w-0 max-w-full rounded-md bg-surface-muted px-2 py-0.5">
            <CallSourceLabel source={source} href={sourceHref?.(source)} />
          </li>
        ) : null}
      </ul>
      {/* A person's mark (D-869), apart from how the call ended. */}
      {detail.follow_up_state ? (
        <p className="mt-1">
          <FollowUpMark state={detail.follow_up_state} />
        </p>
      ) : null}
      <CallerLines detail={detail} />
      </div>
      {actions ? <div className="max-w-full">{actions}</div> : null}
    </div>
  );
}

/** What an owner would otherwise wonder about this call's number, charge or ending. */
function CallerLines({ detail }: { detail: CallDetail }) {
  return (
    <>
      {/* D-746: a forwarded call that showed your own number, and our forwarding test. */}
      {detail.caller_id_hidden && (
        <span className="mt-1 block text-meta text-ink-muted">
          Number hidden. Your agent asked for one.
        </span>
      )}
      {detail.forwarding_test && (
        <span className="mt-1 block text-meta text-ink-muted">Forwarding test. Not charged.</span>
      )}
      {/* D-855, D-859: a test call to a number the owner typed, a free trial's or a paying
          account's, so it must not say which of the two pays for it. */}
      {detail.test_call && !detail.forwarding_test && (
        <span className="mt-1 block text-meta text-ink-muted">
          Your own test call. On a free trial it uses trial minutes.
        </span>
      )}
      {/* D-835: a whole-line forward put the caller through to a phone. */}
      {detail.forwarded_to_phone && (
        <span className="mt-1 block text-meta text-ink-muted">
          Put through to your phone. Not recorded.
        </span>
      )}
      {/* D-842: a call that was waiting to be placed and never rang; the server's sentence. */}
      {detail.not_placed_reason && <span className="mt-1 block text-meta text-ink-muted">{detail.not_placed_reason}</span>}
    </>
  );
}

/**
 * The same facts as the top of a converted page: how the call ended as the coloured label the call
 * log shows, the agent by its mark, and the page's actions.
 */
export function CallTop({
  detail,
  actions,
  back,
  sourceHref,
}: {
  detail: CallDetail;
  actions: ReactNode;
  back: PageTopProps["back"];
  sourceHref: (source: CallSource) => string;
}) {
  const named = Boolean(detail.lead_name?.trim());
  const source = callSource(detail);
  const live = isLive(detail);
  const { words, family } = callResult(detail);
  const facts = [
    detail.direction === "outbound" ? "Outgoing" : "Incoming",
    formatIST(detail.started_at),
    detail.duration_s == null ? null : formatDuration(detail.duration_s),
  ].filter((fact): fact is string => Boolean(fact));
  return (
    <PageTop
      back={back}
      title={callTitle(detail)}
      status={
        <>
          {live ? (
            <span className="inline-flex items-center gap-1.5 text-meta font-semibold text-brand-strong">
              <LiveDot />
              {words}
            </span>
          ) : (
            <ResultChip family={family}>{words}</ResultChip>
          )}
          <NeedsYouMark call={detail} />
          {/* A person's mark (D-869), apart from how the call ended. */}
          <FollowUpMark state={detail.follow_up_state} />
          {detail.test_call && <TestCallTag />}
        </>
      }
      summary={
        <span className="flex flex-col gap-1">
          <span role="list" aria-label="About this call" className="flex flex-wrap items-center gap-x-3 gap-y-1 tabular-nums">
            {/* With no lead name the number is the title, so only its copy button sits here. */}
            {detail.caller_e164 && (
              <span role="listitem" className="inline-flex items-center gap-1 text-ink">
                {named ? <MonoValue>{formatPhone(detail.caller_e164)}</MonoValue> : null}
                <CopyButton value={detail.caller_e164} label="Copy phone number" />
              </span>
            )}
            {facts.map((fact) => (
              <span key={fact} role="listitem" className="whitespace-nowrap">
                {fact}
              </span>
            ))}
            {detail.agent_name ? (
              <span role="listitem" className="min-w-0 text-ink">
                <AgentName id={detail.agent_id} name={detail.agent_name} />
              </span>
            ) : null}
            {source ? (
              <span role="listitem" className="flex min-w-0 max-w-full">
                <CallSourceLabel source={source} href={sourceHref(source)} />
              </span>
            ) : null}
          </span>
          <CallerLines detail={detail} />
        </span>
      }
      actions={actions}
    />
  );
}
