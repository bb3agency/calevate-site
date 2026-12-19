"use client";

import { useState, type ReactNode } from "react";

import { ModalDialog } from "./modalDialog";
import { ActionButton, retryCanCure, type FeedbackStatus } from "./arc/feedback";
import { ProblemNotice } from "./ui";

/**
 * "Are you sure?" for the actions a client cannot take back — ONE dialog, not one per
 * screen.
 *
 * Three controls in the client console fired an irreversible or high-consequence mutation
 * on a single unconfirmed click: turning off an integration endpoint (a `DELETE` with no
 * re-activate route, so the client's live CRM feed stops and re-adding mints a NEW signing
 * secret), removing a colleague's access, and un-suppressing a number on the do-not-call
 * list (which puts a real person back in the dial pool under TCCCPR). Each is the case
 * NN/g reserves a confirmation dialog for — "irreversible actions", with the copy
 * describing the CONSEQUENCE rather than restating the command
 * (https://www.nngroup.com/articles/confirmation-dialog/, read 25 Aug 2026) — and GOV.UK's
 * Button guidance is more specific still: where an action "cannot easily be undone or
 * might have serious consequences", the final confirmation is a warning button
 * (https://design-system.service.gov.uk/components/button/, read 25 Aug 2026). A confirmation
 * that takes nothing away asks for `tone="primary"`.
 *
 * ## Why a shared component rather than three dialogs
 *
 * Built on `ModalDialog` (scrim, focus trap, portal). CLAUDE.md: one way per problem. `aiExtraDialog.tsx` is this repo's accessible-dialog
 * reference — `role="dialog"` + `aria-modal` + `aria-labelledby`/`aria-describedby` and
 * the full APG focus contract through `useFocusTrap` — and it is deliberately NOT
 * generalised, because it is the one thing in the console that debits a wallet and there
 * may only be one statement about what a client's money buys. This is its sibling for the
 * OTHER shape: a consequence, a refusal slot, and two buttons. Three hand-rolled copies
 * would be three focus traps to get right and three places for the safe answer to drift
 * into the wrong DOM position.
 *
 * ## Two things that are decisions, not layout
 *
 * 1. **Cancel comes FIRST in DOM order**, so a keyboard reaches the safe answer with
 *    fewer keystrokes — the same argument `AcceptChargeDialog` makes for "Not now".
 * 2. **Focus lands on the CONTAINER**, not on a button. The container is labelled by its
 *    heading and described by its body, so a screen reader reads the consequence before
 *    it reads either choice; landing on "Cancel" would announce a button and say nothing
 *    about what it declines.
 *
 * The refusal renders INSIDE the panel, because that is where the decision is being made:
 * closing the dialog to show the error elsewhere leaves a person unsure whether the thing
 * happened.
 */
export function ConfirmDialog({
  title,
  confirmLabel,
  pendingLabel,
  cancelLabel = "Cancel",
  tone = "danger",
  pending = false,
  status,
  successLabel = "Done",
  confirmDisabled = false,
  error,
  onCancel,
  onConfirm,
  children,
}: {
  /** What is about to happen, naming the target. Becomes the dialog's accessible name. */
  title: string;
  /** The confirm button's label. Say the action, never "OK" — "OK" confirms nothing. */
  confirmLabel: string;
  /** What the confirm button's face says while the mutation is in flight. */
  pendingLabel: string;
  cancelLabel?: string;
  /**
   * `primary` (green) for a step forward that takes nothing away: buying, starting, posting.
   * `danger` (red) for one that removes, stops or overwrites something. Red is the default, so a
   * dialog that says nothing errs towards the warning.
   */
  tone?: "primary" | "danger";
  /** The in-flight flag, for a caller without the kit's feedback; `status` supersedes it. */
  pending?: boolean;
  /**
   * The action's state from `useActionFeedback(...).status`: the confirm button shows
   * pending, then its tick or its failure, on the button itself.
   */
  status?: FeedbackStatus;
  /** One past-tense word for the success face, for a caller that keeps the dialog open. */
  successLabel?: string;
  /** Holds the confirm button until the body's own gate is met (a typed confirmation). */
  confirmDisabled?: boolean;
  error: unknown;
  onCancel: () => void;
  onConfirm: () => void;
  /** The consequence, in the client's own terms. Rendered as the dialog's description. */
  children: ReactNode;
}) {
  // A refusal from an earlier opening belongs to a try the person already closed; shown again,
  // it reads as the answer to a press they have not made. Each caller mounts the dialog per
  // opening, so what is there at mount is that earlier try's, and a new press brings a new one.
  const [earlier] = useState(() => error);
  const stale = earlier != null && Object.is(error, earlier);
  const fresh = stale ? null : error;
  const given: FeedbackStatus = status ?? (pending ? "pending" : "idle");
  const shown: FeedbackStatus = given === "error" && stale ? "idle" : given;
  return (
    <ModalDialog
      title={title}
      description={children}
      // Escape and swipe-to-dismiss are refused while the confirmed write is in flight, as
      // Cancel is: closing mid-write hides the answer and invites the action twice.
      onClose={() => {
        if (shown !== "pending") onCancel();
      }}
      actions={
        <>
          <ActionButton variant="secondary" onClick={onCancel} disabled={shown === "pending"}>
            {cancelLabel}
          </ActionButton>
          <ActionButton
            variant={tone}
            status={shown}
            // A refusal the server calls final never wears "Try again".
            retryable={retryCanCure(error)}
            pendingLabel={pendingLabel}
            successLabel={successLabel}
            onClick={onConfirm}
            disabled={confirmDisabled}
          >
            {confirmLabel}
          </ActionButton>
        </>
      }
    >
      {fresh != null && (
        <div className="mt-3">
          <ProblemNotice error={fresh} />
        </div>
      )}
    </ModalDialog>
  );
}
