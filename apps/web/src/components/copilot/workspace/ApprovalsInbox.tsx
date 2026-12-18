"use client";

import { useState } from "react";
import { ChevronDown } from "lucide-react";

import { EmptySketch } from "@/components/console/emptySketch";
import { EmptyState } from "@/components/console/emptyState";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { ProblemNotice, Skeleton, formatIST } from "@/components/ui";
import type { Session } from "@/lib/api/client";
import {
  useApprovalPreview,
  useApproveAction,
  useCopilotApprovals,
  useRejectAction,
  type CopilotActionOut,
} from "@/lib/copilot/workspace";

import { PlanCard } from "../PlanCard";

/**
 * THE APPROVALS INBOX: the steps a background task or a routine reached that call someone,
 * spend money or cannot be undone, waiting for a person (D-694).
 *
 * Nothing here runs on its own. Opening a row asks the server what approving would do NOW
 * (the planner re-run against today's records), so the person reads what changes, the cost
 * and whether it can be taken back before the button that does it — and Approve is offered
 * only while that reading says the step still applies.
 */
export function ApprovalsInbox({ session }: { session: Session }) {
  const approvals = useCopilotApprovals(session);
  const rows = approvals.data?.actions ?? [];
  // What the last decision did, in the server's words. It stays after the row leaves.
  const [result, setResult] = useState<string | null>(null);
  const said = result ? (
    <p role="status" className="mb-3 text-body text-ink">
      {result}
    </p>
  ) : null;

  if (approvals.error != null && approvals.data === undefined) {
    return <ProblemNotice error={approvals.error} onRetry={() => void approvals.refetch()} />;
  }
  if (approvals.data === undefined) return <Skeleton rows={3} label="Loading approvals…" />;
  if (rows.length === 0) {
    return (
      <>
      {said}
      <EmptyState
        illustration={<EmptySketch kind="attention" />}
        message="Nothing is waiting for you."
        hint="Calls, spending and changes that can't be undone wait here for you."
      />
      </>
    );
  }
  return (
    <>
    {said}
    <ul className="-my-2 divide-y divide-line border-y border-line" aria-label="Waiting for your approval">
      {rows.map((row) => (
        <ApprovalRow key={row.id} session={session} row={row} onResult={setResult} />
      ))}
    </ul>
    </>
  );
}

function ApprovalRow({
  session,
  row,
  onResult,
}: {
  session: Session;
  row: CopilotActionOut;
  onResult: (sentence: string) => void;
}) {
  const [open, setOpen] = useState(false);
  // A staged PLAN (D-893) is shown as the plan card itself, not as a preview of one.
  const plan = row.plan_id ?? null;
  const preview = useApprovalPreview(session, open && plan === null ? row.id : null);
  const approve = useApproveAction(session, row.confirm_action ?? null);
  // A decided row leaves the inbox; the server's sentence stays above the list (`onResult`)
  // and a refusal is drawn in the row.
  const approveFeedback = useActionFeedback(approve, { errorDisplay: "inline" });
  const reject = useRejectAction(session);
  const rejectFeedback = useActionFeedback(reject, { errorDisplay: "inline" });
  const detailsId = `approval-${row.id}`;
  const ready = preview.data !== undefined && preview.data.still_applies;

  return (
    <li>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={detailsId}
        onClick={() => setOpen((value) => !value)}
        className="press flex w-full min-w-0 items-start gap-3 px-1 py-3.5 text-left hover:bg-ink/[0.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
      >
        <span className="min-w-0 flex-1">
          <span className="block break-words text-body font-semibold text-ink [overflow-wrap:anywhere]">
            {row.summary ?? "A change waiting for you"}
          </span>
          <span className="mt-0.5 block text-meta text-ink-muted">
            Asked {formatIST(row.created_at)}
            {row.job_id !== null ? " · from a background task" : ""}
          </span>
        </span>
        <ChevronDown
          aria-hidden
          className={`mt-0.5 h-4 w-4 shrink-0 text-ink-faint transition-transform duration-(--duration-fast) ease-out ${
            open ? "rotate-180" : ""
          }`}
        />
      </button>

      {open && plan !== null && (
        <div id={detailsId} className="space-y-3 border-t border-line px-4 py-3">
          <PlanCard
            session={session}
            planId={plan}
            decision={{ kind: "approval", actionId: row.id, confirmAction: row.confirm_action ?? null }}
            onDecided={(outcome) =>
              onResult(
                outcome === "approved"
                  ? "Approved. It is running now; its result will show here and on the bell."
                  : outcome === "cancelled"
                    ? "Cancelled. Nothing was changed."
                    : `Nothing to do. ${outcome.notRun}`,
              )
            }
          />
          <ActionButton
            variant="secondary"
            status={rejectFeedback.status}
            disabled={approve.isPending}
            onClick={() =>
              reject.mutate(row.id, { onSuccess: () => onResult("Declined. Nothing was changed.") })
            }
            successLabel="Declined"
          >
            Decline
          </ActionButton>
          {reject.error != null && <ProblemNotice error={reject.error} />}
        </div>
      )}
      {open && plan === null && (
        <div id={detailsId} className="space-y-3 border-t border-line px-4 py-3">
          {preview.error != null && (
            <ProblemNotice error={preview.error} onRetry={() => void preview.refetch()} />
          )}
          {preview.data === undefined && preview.error == null && (
            <Skeleton rows={3} label="Checking what this would change…" />
          )}
          {preview.data !== undefined && (
            <>
              <p className="text-body font-semibold text-ink">{preview.data.title}</p>
              {preview.data.still_applies ? (
                <dl className="grid grid-cols-1 gap-x-4 gap-y-2 text-sm sm:grid-cols-[8rem_minmax(0,1fr)]">
                  <dt className="text-ink-faint">What changes</dt>
                  <dd className="min-w-0 break-words text-ink [overflow-wrap:anywhere]">
                    {preview.data.summary}
                  </dd>
                  {preview.data.current != null && (
                    <>
                      <dt className="text-ink-faint">Now</dt>
                      <dd className="min-w-0 break-words text-ink-muted">{preview.data.current}</dd>
                    </>
                  )}
                  {preview.data.proposed != null && (
                    <>
                      <dt className="text-ink-faint">After</dt>
                      <dd className="min-w-0 break-words text-ink">{preview.data.proposed}</dd>
                    </>
                  )}
                  <dt className="text-ink-faint">Cost</dt>
                  <dd className="min-w-0 text-ink">{preview.data.cost ?? "Nothing"}</dd>
                  <dt className="text-ink-faint">Can it be undone?</dt>
                  <dd className="min-w-0 break-words text-ink">{preview.data.reversal}</dd>
                  <dt className="text-ink-faint">Decide by</dt>
                  <dd className="min-w-0 text-ink-muted">{formatIST(preview.data.expires_at)}</dd>
                </dl>
              ) : (
                <p className="text-sm text-ink-muted">{preview.data.refusal}</p>
              )}
            </>
          )}
          {approve.error != null && <ProblemNotice error={approve.error} />}
          {reject.error != null && <ProblemNotice error={reject.error} />}
          <div className="flex flex-wrap gap-2">
            <ActionButton
              status={approveFeedback.status}
              disabled={!ready || reject.isPending}
              onClick={() =>
                approve.mutate(row.id, {
                  onSuccess: (result) =>
                    onResult(`${result.applied ? "Approved and done" : "Nothing to do"}. ${result.detail}`),
                })
              }
              successLabel="Approved"
            >
              Approve
            </ActionButton>
            <ActionButton
              variant="secondary"
              status={rejectFeedback.status}
              disabled={approve.isPending}
              onClick={() =>
                reject.mutate(row.id, {
                  onSuccess: () => onResult("Declined. Nothing was changed."),
                })
              }
              successLabel="Declined"
            >
              Decline
            </ActionButton>
          </div>
        </div>
      )}
    </li>
  );
}
