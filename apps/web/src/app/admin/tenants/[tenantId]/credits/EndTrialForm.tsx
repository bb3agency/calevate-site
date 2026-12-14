"use client";

import { useState } from "react";
import { CircleAlert } from "lucide-react";

import { ActionButton, type FeedbackStatus } from "@/components/arc/feedback";
import { FIELD, NoticeBox, RestrictionNote, formatIST } from "@/components/ui";
import { WriteFailure } from "@/app/admin/writeFailure";
import { useAdminAccess } from "@/app/admin/access";
import { trialStatusLabel, useEndTrial, type TrialOutcome } from "@/lib/api/trials";

import { useUnsavedGuard } from "@/lib/useUnsavedGuard";

import { resetIfSettled } from "@/app/admin/resetIfSettled";

import { Field, describedBy } from "./fields";

/**
 * ENDING a trial — converted (they bought) or stopped (we ended it).
 *
 * Its own file rather than a section of `TrialPanel.tsx`, by subject (UX-DOCTRINE §6):
 * this act and its opposite carry deliberately different ceremony, and splitting them by
 * subject is what keeps that difference legible rather than buried in one long component.
 */

interface EndDraft {
  outcome: TrialOutcome | "";
  reason: string;
}

const NO_END: EndDraft = { outcome: "", reason: "" };

/**
 * End the open trial.
 *
 * A step-up bound to the outcome (D-731), sent by `useEndTrial`. What the panel insists on
 * is naming which ending it is, because the two decide whether this client's leads, calls
 * and transcripts survive. "Converted" makes the account paid with no payment recorded,
 * so it is a super admin's choice (`billing:comp`, D-890); an operator may only stop one.
 */
export function EndTrialForm({
  clientName,
  end,
  status,
  write,
}: {
  clientName: string;
  end: ReturnType<typeof useEndTrial>;
  /** The write's state, from the feedback made beside the mutation in `TrialPanel`. */
  status: FeedbackStatus;
  write: ReturnType<typeof useAdminAccess>;
}) {
  const comp = useAdminAccess("billing:comp", "mark a trial converted");
  const [draft, setDraft] = useState<EndDraft>(NO_END);
  useUnsavedGuard(draft !== NO_END);
  const set = (key: keyof EndDraft, value: string) => {
    setDraft((prev) => ({ ...prev, [key]: value }) as EndDraft);
    resetIfSettled(end);
  };
  const reason = draft.reason.trim();
  const ready = write.allowed && draft.outcome !== "" && reason.length >= 3;

  return (
    <form
      className="space-y-4"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (draft.outcome === "") return;
        end.mutate({ outcome: draft.outcome, reason }, { onSuccess: () => setDraft(NO_END) });
      }}
    >
      <Field
        label="How it ended"
        id="trial-outcome"
        hint="“Expired” is not on this list: that is the clock's own verdict, and recording a trial we stopped as one that ran its course is a different fact about the same client."
        error={null}
      >
        <select
          id="trial-outcome"
          value={draft.outcome}
          disabled={!write.allowed}
          onChange={(event) => set("outcome", event.target.value)}
          aria-describedby={describedBy("trial-outcome", false)}
          className={FIELD}
        >
          <option value="">Choose how this trial ended…</option>
          <option value="converted" disabled={!comp.allowed}>
            {comp.allowed ? "They bought — converted" : "Converted — super admins only"}
          </option>
          <option value="stopped">We ended it — stopped</option>
        </select>
      </Field>

      <Field
        label="Why this trial is ending (required)"
        id="trial-end-reason"
        hint="Required. Stored on the trial."
        error={
          draft.reason.trim() !== "" && reason.length < 3
            ? "Say why in at least a few words."
            : null
        }
      >
        <input
          id="trial-end-reason"
          value={draft.reason}
          disabled={!write.allowed}
          onChange={(event) => set("reason", event.target.value)}
          maxLength={500}
          aria-describedby={describedBy(
            "trial-end-reason",
            draft.reason.trim() !== "" && reason.length < 3,
          )}
          className={FIELD}
        />
      </Field>

      <div className="flex gap-3 border-l-2 border-danger py-1 pl-4 text-body">
        <CircleAlert aria-hidden className="mt-0.5 h-4 w-4 shrink-0 text-ink-muted" />
        <div className="min-w-0">
          <p className="font-semibold text-ink">
            This ends {clientName}&apos;s trial now and starts a fresh counting period
          </p>
          <p className="mt-1 text-ink-muted">
            Their usage figures restart from zero, as on the 1st. Nothing is deleted. With
            an empty wallet, outgoing calls and answering stop from the next call, so record
            any payment first.
          </p>
          <p className="mt-1 text-ink-muted">
            <span className="font-semibold">Converted</span> keeps this client&apos;s
            leads, calls and transcripts for good.{" "}
            <span className="font-semibold">Stopped</span> schedules a tenant erasure for
            the end of the grace period agreed when the trial was opened, unless this client
            has already paid.
          </p>
        </div>
      </div>

      {end.error != null && <WriteFailure error={end.error} actionLabel="End this trial" />}
      {end.data && (
        <NoticeBox
          tone="ok"
          title={`Trial ended: ${trialStatusLabel(end.data.status)}`}
        >
          <p className="mt-1">
            {end.data.erase_after
              ? `They did not convert, so their data becomes erasable on ${formatIST(end.data.erase_after)}.`
              : end.data.status === "converted"
                ? "They bought, so their leads, calls and transcripts are kept."
                : "They have paid before, so their leads, calls and transcripts are kept."}
          </p>
        </NoticeBox>
      )}

      <ActionButton
        type="submit"
        variant="secondary"
        title={write.reason ?? undefined}
        status={status}
        pendingLabel="Ending…"
        successLabel="Ended"
        disabled={!ready}
      >
        End this trial
      </ActionButton>

      <RestrictionNote reason={write.reason} />
    </form>
  );
}
