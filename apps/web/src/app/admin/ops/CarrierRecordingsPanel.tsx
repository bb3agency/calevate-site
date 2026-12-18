"use client";

import { useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { StatusPill } from "@/components/console/statusPill";
import { ProblemNotice, SECONDARY_BUTTON_SM, Skeleton, formatIST } from "@/components/ui";
import {
  useCarrierRecording,
  useCarrierRecordings,
  useDeleteCarrierRecording,
  type CarrierRecording,
} from "@/lib/api/carrierRecordings";

import type { OpsAccess } from "./opsAccess";
import { ToolFold } from "./ToolFold";

/**
 * RECORDINGS AT THE PHONE COMPANY. Primary job: *look at one, then delete it.*
 *
 * Our loop records into our own store and never asks Plivo to, so anything listed here is a
 * stray, behind a link that is public unless HTTP Auth on recordings is on. Deleting is permanent,
 * so the recording is read again and shown before the delete button appears.
 */
export function CarrierRecordingsPanel({ access }: { access: OpsAccess }) {
  const list = useCarrierRecordings(access.allowed);
  const [openId, setOpenId] = useState<string | null>(null);
  if (!access.allowed) return null;
  const rows = list.data?.recordings ?? [];
  return (
    <ToolFold
      id="carrier-recordings"
      title="Carrier recordings"
      description="Recordings Plivo holds from the last 29 days. We never ask it to record."
      read={list.error ? "failed" : list.data ? "read" : "reading"}
      owed={rows.length > 0}
      state={
        !list.data ? null : !list.data.connected ? (
          "Not connected"
        ) : (
          <StatusPill tone={list.data.total > 0 ? "warn" : "ok"}>{list.data.total} held</StatusPill>
        )
      }
    >
      {list.error ? (
        <ProblemNotice error={list.error} onRetry={() => void list.refetch()} />
      ) : !list.data ? (
        <Skeleton rows={2} />
      ) : !list.data.connected ? (
        <p className="text-body text-ink-muted">Plivo&apos;s account keys are not saved.</p>
      ) : rows.length === 0 ? (
        <p className="text-body text-ink-muted">None.</p>
      ) : (
        <div className="space-y-3">
          {list.data.total > rows.length && (
            <p className="text-meta text-ink-muted">
              Showing {rows.length} of {list.data.total}.
            </p>
          )}
          <ul className="divide-y divide-line" aria-label="Carrier recordings">
            {rows.map((row) => (
              <li key={row.recording_id} className="py-3 first:pt-0 last:pb-0">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                  <p className="min-w-0 flex-1 text-body text-ink [overflow-wrap:anywhere]">
                    {describe(row)}
                  </p>
                  <button
                    type="button"
                    className={SECONDARY_BUTTON_SM}
                    aria-expanded={openId === row.recording_id}
                    onClick={() => setOpenId(openId === row.recording_id ? null : row.recording_id)}
                  >
                    {openId === row.recording_id ? "Close" : "Look at it"}
                  </button>
                </div>
                {openId === row.recording_id && (
                  <Recording recordingId={row.recording_id} />
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
    </ToolFold>
  );
}

function describe(row: CarrierRecording): string {
  const when = row.added_at ? formatIST(row.added_at) : "Unknown time";
  const length = row.duration_s === null ? "" : ` · ${row.duration_s} s`;
  return `${when}${length} · call ${row.call_id ?? "unknown"}`;
}

/** Read again before the delete is offered; the list drops it once it is gone. */
function Recording({ recordingId }: { recordingId: string }) {
  const seen = useCarrierRecording(recordingId);
  const remove = useDeleteCarrierRecording();
  const feedback = useActionFeedback(remove, {
    errorDisplay: "inline",
    successToast: "Recording deleted",
  });
  if (seen.error) return <ProblemNotice error={seen.error} onRetry={() => void seen.refetch()} />;
  if (!seen.data) return <Skeleton rows={1} />;
  const row = seen.data;
  return (
    <div className="mt-3 space-y-3 border-l-2 border-line pl-3">
      <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-meta">
        <dt className="text-ink-muted">Recording</dt>
        <dd className="font-mono [overflow-wrap:anywhere]">{row.recording_id}</dd>
        <dt className="text-ink-muted">Plivo call</dt>
        <dd className="font-mono [overflow-wrap:anywhere]">{row.call_id ?? "—"}</dd>
        <dt className="text-ink-muted">Made</dt>
        <dd>{row.added_at ? formatIST(row.added_at) : "—"}</dd>
        <dt className="text-ink-muted">Length</dt>
        <dd>{row.duration_s === null ? "—" : `${row.duration_s} s`}</dd>
        <dt className="text-ink-muted">Kind</dt>
        <dd>{[row.kind, row.file_format].filter(Boolean).join(", ") || "—"}</dd>
      </dl>
      <p className="text-meta text-ink-muted">Deleting it at Plivo is permanent.</p>
      {remove.error != null && <ProblemNotice error={remove.error} />}
      <ActionButton
        variant="secondary-sm"
        status={feedback.status}
        pendingLabel="Deleting"
        successLabel="Deleted"
        onClick={() => feedback.run(row.recording_id)}
      >
        Delete this recording
      </ActionButton>
    </div>
  );
}
