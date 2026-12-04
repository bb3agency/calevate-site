"use client";

import type { ReactNode } from "react";

import { MonoValue, formatDuration, formatIST, formatPhone } from "@/components/ui";
import { CopyButton } from "@/components/interior/copy-button";
import { LiveDot } from "@/components/console/liveCalls";
import type { CallDetail } from "@/lib/api/client";
import { callTitle } from "@/lib/callReview";

import { FollowUpMark, TestCallTag, isLive } from "../callColumns";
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
      {/* D-746: a forwarded call that showed your own number, and our forwarding test. */}
      {detail.caller_id_hidden && (
        <p className="mt-1 text-meta text-ink-muted">
          Number hidden. Your agent asked for one.
        </p>
      )}
      {detail.forwarding_test && (
        <p className="mt-1 text-meta text-ink-muted">Forwarding test. Not charged.</p>
      )}
      {/* D-855, D-859: a test call to a number the owner typed, a free trial's or a paying
          account's, so it must not say which of the two pays for it. */}
      {detail.test_call && !detail.forwarding_test && (
        <p className="mt-1 text-meta text-ink-muted">
          A test call you made. On a free trial it uses your trial minutes.
        </p>
      )}
      {/* D-835: a whole-line forward put the caller through to a phone. */}
      {detail.forwarded_to_phone && (
        <p className="mt-1 text-meta text-ink-muted">
          Put through to your phone. Not recorded.
        </p>
      )}
      {/* D-842: a call that was waiting to be placed and never rang; the server's sentence. */}
      {detail.not_placed_reason && <p className="mt-1 text-meta text-ink-muted">{detail.not_placed_reason}</p>}
      </div>
      {actions ? <div className="max-w-full">{actions}</div> : null}
    </div>
  );
}
