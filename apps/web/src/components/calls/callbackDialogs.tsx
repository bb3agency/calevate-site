"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { CalendarClock, PhoneOff } from "lucide-react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { useCallbackWhen } from "@/components/calls/followUpActions";
import { ConfirmDialog } from "@/components/confirmDialog";
import { ModalDialog } from "@/components/modalDialog";
import { ProblemNotice, formatIST } from "@/components/ui";
import { windowWords } from "@/app/c/[slug]/campaigns/callingWindow";
import { useCancelCallback, useMoveCallback } from "@/lib/api/callbacks";
import type { Session } from "@/lib/api/client";

/**
 * Cancelling and moving a call-back that has not rung: the dialogs the Call-backs screen and
 * the call it was booked on share, so both say the same thing and both close only once the
 * server has done it.
 */
export function CancelCallbackDialog({
  title = "Cancel this call-back?",
  confirmLabel = "Yes, cancel it",
  keepLabel = "Keep it",
  children,
  status,
  retryable,
  error,
  onClose,
  onConfirm,
}: {
  title?: string;
  confirmLabel?: string;
  keepLabel?: string;
  /** Which one: the person and its time. */
  children?: ReactNode;
  status: ReturnType<typeof useActionFeedback>["status"];
  retryable?: boolean;
  error: unknown;
  onClose: () => void;
  onConfirm: () => void;
}) {
  return (
    <ConfirmDialog
      title={title}
      confirmLabel={confirmLabel}
      pendingLabel="Cancelling…"
      cancelLabel={keepLabel}
      status={status}
      retryable={retryable}
      error={error}
      onCancel={onClose}
      onConfirm={onConfirm}
    >
      {children}
      <p>
        <strong className="font-semibold text-ink">Nobody tells them.</strong> Ring them if it matters.
      </p>
    </ConfirmDialog>
  );
}

export function MoveCallbackDialog({
  title = "Move this call-back",
  description,
  confirmLabel = "Move it",
  from,
  status,
  retryable,
  error,
  onClose,
  onMove,
}: {
  title?: string;
  description: ReactNode;
  confirmLabel?: string;
  /** The time it is booked for now, which the picker starts from. */
  from?: string;
  status: ReturnType<typeof useActionFeedback>["status"];
  retryable?: boolean;
  error: unknown;
  onClose: () => void;
  onMove: (at: string) => void;
}) {
  const when = useCallbackWhen(from);
  const submit = () => {
    const at = when.check();
    if (at) onMove(at);
  };
  return (
    <ModalDialog
      title={title}
      description={description}
      // As `ConfirmDialog`: closing mid-write would hide what came of it.
      onClose={() => {
        if (status !== "pending") onClose();
      }}
      actions={
        <>
          <ActionButton variant="secondary" onClick={onClose} disabled={status === "pending"}>
            Keep the time
          </ActionButton>
          <ActionButton status={status} retryable={retryable} successLabel="Moved" pendingLabel="Moving…" onClick={submit}>
            {confirmLabel}
          </ActionButton>
        </>
      }
    >
      <form
        className="mt-4 space-y-4"
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        {when.fields}
        <ProblemNotice error={error} />
      </form>
    </ModalDialog>
  );
}

/**
 * Move and Cancel, beside the time of a call-back that is still waiting. Kept mounted once it
 * is not: a page that learns meanwhile that it is ringing must not take away an open dialog
 * with the reason in it.
 */
export function CallbackControls({
  session,
  callback,
  onGone,
}: {
  session: Session;
  callback: { id: string; due_at: string; status: string };
  /** The buttons left after being used: put the keyboard somewhere that says what happened. */
  onGone?: () => void;
}) {
  const [open, setOpen] = useState<"cancel" | "move" | null>(null);
  const cancel = useCancelCallback(session);
  const move = useMoveCallback(session);
  const cancelFeedback = useActionFeedback(cancel, {
    errorDisplay: "inline",
    successToast: "Call-back cancelled",
    successDescription: "Nobody will ring them for it.",
  });
  const moveFeedback = useActionFeedback(move, {
    errorDisplay: "inline",
    successToast: (row) => `Moved to ${formatIST(row.requested_at)}`,
  });
  const waiting = callback.status === "scheduled";
  const used = useRef(false);
  useEffect(() => {
    if (waiting || open !== null || !used.current) return;
    used.current = false;
    onGone?.();
  }, [waiting, open, onGone]);
  const show = (dialog: "cancel" | "move") => {
    used.current = true;
    setOpen(dialog);
  };
  const close = () => {
    // Closed without a try, so nothing changed; after a refusal the buttons may be gone.
    used.current = cancel.isError || move.isError;
    cancel.reset();
    move.reset();
    setOpen(null);
  };
  const due = formatIST(callback.due_at);
  return (
    <>
      {waiting && (
        <div className="mt-3 flex flex-wrap gap-2">
          <ActionButton
            variant="secondary-sm"
            onClick={() => show("move")}
            className="whitespace-nowrap max-sm:min-h-11"
          >
            <CalendarClock aria-hidden className="h-3.5 w-3.5" />
            Move
          </ActionButton>
          <ActionButton
            variant="secondary-sm"
            onClick={() => show("cancel")}
            className="whitespace-nowrap max-sm:min-h-11"
          >
            <PhoneOff aria-hidden className="h-3.5 w-3.5" />
            Cancel call-back
          </ActionButton>
        </div>
      )}
      {open === "cancel" && (
        <CancelCallbackDialog
          status={cancelFeedback.status}
          retryable={cancelFeedback.retryable}
          error={cancel.error}
          onClose={close}
          onConfirm={() => cancel.mutate(callback.id, { onSuccess: () => setOpen(null) })}
        >
          <p>
            Due <strong className="font-semibold text-ink">{due}</strong>
          </p>
        </CancelCallbackDialog>
      )}
      {open === "move" && (
        <MoveCallbackDialog
          from={callback.due_at}
          description={`Now due ${due}. Pick a time, ${windowWords()}.`}
          status={moveFeedback.status}
          retryable={moveFeedback.retryable}
          error={move.error}
          onClose={close}
          onMove={(at) =>
            move.mutate({ callbackId: callback.id, at }, {
              onSuccess: () => {
                used.current = false;
                setOpen(null);
              },
            })
          }
        />
      )}
    </>
  );
}
