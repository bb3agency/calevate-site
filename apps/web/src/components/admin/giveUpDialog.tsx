"use client";

import Link from "next/link";
import type { ReactNode } from "react";

import type { FeedbackStatus } from "@/components/arc/feedback";
import { ConfirmDialog } from "@/components/confirmDialog";
import { NoticeBox, SECONDARY_BUTTON_SM } from "@/components/ui";
import { codeOf } from "@/lib/authn/problems";

/** What the server answers when a client's callers would be left with nobody
 *  (`apps/api/campaigns/last_number.py`). */
export const LAST_NUMBER_CODE = "number_is_the_last_that_answers";

/**
 * Giving a number up, wherever the button is. The server refuses a client's last number that
 * answers; the same dialog then says so, points at the way to a new one, and offers the press that
 * gives it up knowingly, which is confirmed by its own string.
 */
export function GiveUpDialog({
  title,
  confirmLabel,
  anywayLabel = "Give it up anyway",
  pendingLabel,
  status,
  error,
  onCancel,
  onConfirm,
  children,
}: {
  title: string;
  confirmLabel: string;
  /** The press that goes past the refusal. */
  anywayLabel?: string;
  pendingLabel: string;
  status: FeedbackStatus;
  error: unknown;
  onCancel: () => void;
  onConfirm: (knowingly: boolean) => void;
  children: ReactNode;
}) {
  const last = codeOf(error) === LAST_NUMBER_CODE;
  return (
    <ConfirmDialog
      title={title}
      confirmLabel={last ? anywayLabel : confirmLabel}
      pendingLabel={pendingLabel}
      // A refusal answered here is not a failure to try again: the button has its own words.
      status={last && status !== "pending" ? "idle" : status}
      error={last ? null : error}
      onCancel={onCancel}
      onConfirm={() => onConfirm(last)}
    >
      {last ? (
        <div role="alert">
          <NoticeBox
            tone="stop"
            title="Callers would reach nobody"
            action={
              <Link href="/admin/new-numbers" className={SECONDARY_BUTTON_SM}>
                Open New numbers
              </Link>
            }
          >
            <p className="mt-1">
              {error instanceof Error ? error.message : "No other number answers."}
            </p>
          </NoticeBox>
        </div>
      ) : (
        children
      )}
    </ConfirmDialog>
  );
}
