"use client";

/**
 * WHAT YOUR AGENTS REMEMBER (W7.3): the callers agents with memory on may remember, and
 * Forget for each.
 *
 * The list is read from this account's own calls. Forget files the same erasure as "Erase a
 * person's data" above, by the call's id so the number never leaves the server. Where the
 * agent's memory is kept somewhere we cannot clear, the server says so
 * (`engine_memory_clearable`) and the dialog does too.
 */

import { useState } from "react";

import { useActionFeedback } from "@/components/arc/feedback";
import { Section } from "@/components/console/section";
import { ConfirmDialog } from "@/components/confirmDialog";
import { ProblemNotice, SECONDARY_BUTTON_SM, Skeleton, formatCountOf, formatISTDate } from "@/components/ui";
import type { Session } from "@/lib/api/client";
import { useActAccess } from "@/lib/api/hooks";
import { useForgetCaller, useRememberedCallers, type RememberedCaller } from "@/lib/api/rememberedCallers";
import { outcomeLabel } from "@/lib/callReview";

import { WhyTip } from "../agreements/_ui/WhyTip";

export const REMEMBER_COPY = {
  title: "What your agents remember",
  description: "Callers your agents may remember from earlier calls.",
  why: "Listed from your own calls with agents whose memory is on. Forget erases what we hold about the person.",
  off: "Memory is off. Every call starts fresh.",
  empty: "Nobody yet.",
  more: "Showing the newest callers only.",
  forget: "Forget",
  confirmTitle: (who: string) => `Forget ${who}?`,
  confirmBody:
    "This erases this person's calls, recordings past the legal hold and lead from your account. It cannot be undone.",
  engineNote: "What the agent itself remembers may stay until we can clear it too.",
  confirm: "Forget this caller",
  pending: "Filing…",
  done: "Erasure filed",
  doneDetail: "It is on the erasure register below.",
} as const;

export function callerName(caller: Pick<RememberedCaller, "lead_name" | "last4">): string {
  return caller.lead_name?.trim() || `Caller ending ${caller.last4}`;
}

export function RememberedCallers({ session }: { session: Session }) {
  const list = useRememberedCallers(session);
  const forget = useForgetCaller(session);
  const feedback = useActionFeedback(forget, {
    errorDisplay: "inline",
    successToast: REMEMBER_COPY.done,
    successDescription: REMEMBER_COPY.doneDetail,
  });
  const access = useActAccess(session, "org:manage", "compliance.erasure_request", "forget a caller");
  const [asking, setAsking] = useState<RememberedCaller | null>(null);
  const staysElsewhere = list.data?.engine_memory_clearable === false;

  return (
    <Section
      title={REMEMBER_COPY.title}
      description={
        <span className="inline-flex flex-wrap items-center gap-x-1">
          {REMEMBER_COPY.description}
          <WhyTip about="what your agents remember" label="How?">
            <p>{REMEMBER_COPY.why}</p>
            {staysElsewhere ? <p>{REMEMBER_COPY.engineNote}</p> : null}
          </WhyTip>
        </span>
      }
    >
      {list.isLoading ? (
        <Skeleton rows={3} label="Loading the callers your agents may remember" />
      ) : list.error || !list.data ? (
        <ProblemNotice error={list.error ?? new Error("The list did not load.")} onRetry={() => void list.refetch()} />
      ) : list.data.callers.length === 0 ? (
        <p className="text-body text-ink-muted">{list.data.memory_on ? REMEMBER_COPY.empty : REMEMBER_COPY.off}</p>
      ) : (
        <>
          {list.data.memory_on ? null : <p className="mb-2 text-body text-ink-muted">{REMEMBER_COPY.off}</p>}
          <ul className="divide-y divide-line border-y border-line">
            {list.data.callers.map((caller) => {
              const outcome = outcomeLabel(caller.last_outcome);
              return (
                <li key={`${caller.call_id}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5">
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium text-ink">{callerName(caller)}</span>
                    <span className="block text-meta text-ink-muted">
                      {caller.agent_name} · {formatCountOf(caller.calls, "call")} · last {formatISTDate(caller.last_call_at)}
                      {outcome ? ` · ${outcome}` : ""}
                    </span>
                  </span>
                  <button
                    type="button"
                    onClick={() => setAsking(caller)}
                    disabled={!access.allowed}
                    title={access.reason ?? undefined}
                    className={`${SECONDARY_BUTTON_SM} shrink-0 enabled:text-danger`}
                  >
                    {REMEMBER_COPY.forget}
                  </button>
                </li>
              );
            })}
          </ul>
          {list.data.more ? <p className="mt-2 text-meta text-ink-muted">{REMEMBER_COPY.more}</p> : null}
        </>
      )}
      {asking ? (
        <ConfirmDialog
          title={REMEMBER_COPY.confirmTitle(callerName(asking))}
          confirmLabel={REMEMBER_COPY.confirm}
          pendingLabel={REMEMBER_COPY.pending}
          status={feedback.status}
          error={feedback.error}
          onCancel={() => {
            feedback.reset();
            setAsking(null);
          }}
          onConfirm={() =>
            forget.mutate(asking.call_id, {
              onSuccess: () => setAsking(null),
            })
          }
        >
          <span className="block">{REMEMBER_COPY.confirmBody}</span>
          {staysElsewhere ? <span className="mt-2 block">{REMEMBER_COPY.engineNote}</span> : null}
        </ConfirmDialog>
      ) : null}
    </Section>
  );
}
