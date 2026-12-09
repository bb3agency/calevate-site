"use client";

import { useEffect, useState } from "react";
import { CheckCircle2, ChevronDown, Undo2 } from "lucide-react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { ProblemNotice, TONE_INK } from "@/components/ui";
import type { Session } from "@/lib/api/client";
import { useUndoAction } from "@/lib/api/copilot";
import type { CopilotAction } from "@/lib/copilot/types";

/**
 * What the assistant HAS ALREADY DONE — a receipt, never an offer.
 *
 * `ProposalCard` and this render two opposite promises and must not look alike: a proposal
 * is an offer with a Confirm button and nothing behind it yet; this is a record of a change
 * that has happened. The heading says "Done", not "Suggestion".
 *
 * ## The Undo (D-694)
 *
 * The server sends a receipt only for an action that is reversible, reaches no caller and
 * spends nothing, and since D-694 it carries `action_id` and `undoable_until`. While that
 * instant is ahead, the receipt offers Undo, which posts back to the action log; the server
 * checks nothing has changed the record since and either puts it back or says why it
 * could not. After the instant, or with no instant (a change that moved nothing), there is
 * nothing to undo and the button is not drawn. `reversal` is still shown in words, because
 * it is also how to take the change back by hand.
 */
export function ActionReceipt({
  action,
  session,
  realm,
}: {
  action: CopilotAction;
  session: Session;
  realm: "client" | "admin";
}) {
  const undo = useUndoAction(session, realm);
  // The receipt itself turns to "Undone" with the server's sentence; a refusal is drawn
  // under it.
  const undoFeedback = useActionFeedback(undo, { errorDisplay: "inline" });
  const [open, setOpen] = useState(() => undoOpen(action));

  // One wake-up at the deadline, `ProposalCard`'s timer shape and its 32-bit ceiling.
  useEffect(() => {
    setOpen(undoOpen(action));
    if (action.undoable_until == null) return;
    const remaining = Date.parse(action.undoable_until) - Date.now();
    if (Number.isNaN(remaining) || remaining <= 0 || remaining > MAX_TIMEOUT_MS) return;
    const timer = setTimeout(() => setOpen(false), remaining);
    return () => clearTimeout(timer);
  }, [action]);

  const undone = undo.data;
  return (
    <div className="border-l-2 border-brand pl-3">
      {/* Folded: Pip's reply already says what changed, so the receipt's words sit behind
          the summary and only Undo stays out (founder, 4 Nov 2026). */}
      <details className="group">
        <summary className="flex cursor-pointer list-none items-center gap-1.5 text-xs font-medium text-ink touch:min-h-11 [&::-webkit-details-marker]:hidden">
          <CheckCircle2 aria-hidden className={`h-3.5 w-3.5 shrink-0 ${undone !== undefined ? TONE_INK.neutral : TONE_INK.ok}`} />
          <span>{undone !== undefined ? "Undone" : action.applied ? "Done" : "Already done"}</span>
          <span className="min-w-0 font-normal text-ink-muted">{action.title}</span>
          <ChevronDown aria-hidden className="h-3.5 w-3.5 shrink-0 transition-transform group-open:rotate-180" />
        </summary>
        <p className="mt-0.5 text-xs text-ink-muted">{undone?.detail ?? action.detail}</p>
        {undone === undefined && (
          <dl className="mt-1.5 space-y-1 text-xs">
            <div className="flex gap-1.5">
              <dt className="shrink-0 text-ink-faint">Where</dt>
              <dd className="text-ink-muted">{action.where}</dd>
            </div>
            <div className="flex gap-1.5">
              <dt className="shrink-0 text-ink-faint">Undo</dt>
              <dd className="text-ink-muted">{action.reversal}</dd>
            </div>
          </dl>
        )}
      </details>
      {undone === undefined && open && action.action_id != null && (
        <ActionButton
          variant="secondary"
          status={undoFeedback.status}
          onClick={() => undoFeedback.run(action.action_id as string)}
          aria-label={`Undo — ${action.title}`}
          className="mt-2"
          successLabel="Undone"
        >
          <Undo2 aria-hidden className="h-3.5 w-3.5" />
          Undo
        </ActionButton>
      )}
      {undo.isError && (
        <div className="mt-2">
          <ProblemNotice error={undo.error} />
        </div>
      )}
    </div>
  );
}

/** `setTimeout` stores its delay in a signed 32-bit int; longer wraps to "now". */
const MAX_TIMEOUT_MS = 2_147_483_647;

/** The server sends a window only for a change that moved something, including on the
 * replayed receipt of a question asked again (`applied: false`, the first change's window). */
function undoOpen(action: CopilotAction): boolean {
  if (action.action_id == null || action.undoable_until == null) return false;
  const until = Date.parse(action.undoable_until);
  return !Number.isNaN(until) && until > Date.now();
}
