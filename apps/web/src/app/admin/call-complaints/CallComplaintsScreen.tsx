"use client";

import { useEffect, useState } from "react";

import { useAdminAccess } from "@/app/admin/access";
import { StatusPill } from "@/components/admin/kit";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { EmptyState } from "@/components/console/emptyState";
import { PageTop } from "@/components/console/pageTop";
import { FoldPanel } from "@/components/console/foldPanel";
import { PageStack } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { SettingRow, SettingRows } from "@/components/console/settingRow";
import { FileDrop } from "@/components/fileDrop";
import { CopyButton } from "@/components/interior/copy-button";
import {
  MonoValue,
  type NoticeTone,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatIST,
  formatISTDate,
} from "@/components/ui";
import {
  AWAITING_PROOF,
  PROOF_ACCEPT,
  PROOF_MAX_BYTES,
  type AdminComplaint,
  useAdminComplaint,
  useAdminComplaints,
  useSendComplaintProof,
  useShowComplaintAddress,
} from "@/lib/api/callComplaints";
import { lookup } from "@/lib/lookup";

const STATUS: Record<string, { label: string; tone: NoticeTone }> = {
  open: { label: "Proof owed", tone: "warn" },
  rejected: { label: "Proof refused", tone: "stop" },
  proof_submitted: { label: "Proof sent", tone: "info" },
  accepted: { label: "Closed", tone: "ok" },
};

const HOUR_MS = 3_600_000;

/** How the deadline reads: past, inside a day, or just the date. */
function dueTone(complaint: AdminComplaint, now: number): NoticeTone {
  if (!AWAITING_PROOF.has(complaint.status)) return "neutral";
  const left = Date.parse(complaint.proof_due_at) - now;
  if (left <= 0) return "stop";
  return left <= 48 * HOUR_MS ? "warn" : "neutral";
}

/**
 * Call complaints: what a phone company forwarded about a client's calls (TRAI's UCC process).
 * The ones that owe proof are the page, soonest deadline first; the answered ones fold under them. Each complaint opens to the consent we recorded
 * for the complainant at that business and the proof upload. We never write the proof: a person
 * makes it from the client's own record of the opt-in.
 */
export function CallComplaintsScreen() {
  const access = useAdminAccess("admin:tenants", "answer call complaints");
  // The address carries a platform key, so only a superadmin may be shown it.
  const setUp = useAdminAccess("platform:config", "set up call complaints");
  const complaints = useAdminComplaints(access.allowed);
  // Moves on every minute, so a due chip turns red when the deadline passes with the page open.
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 60_000);
    return () => clearInterval(timer);
  }, []);
  if (access.refused) return <RestrictionNote reason={access.reason} />;

  const owed = (complaints.data ?? []).filter((c) => AWAITING_PROOF.has(c.status));
  const answered = (complaints.data ?? []).filter((c) => !AWAITING_PROOF.has(c.status));
  const firstDue = owed.reduce<string | null>(
    (soonest, c) => (soonest === null || Date.parse(c.proof_due_at) < Date.parse(soonest) ? c.proof_due_at : soonest),
    null,
  );

  return (
    <PageStack>
      <PageTop
        summaryPending={complaints.isLoading}
        summary={
          complaints.isLoading ? undefined : (
            <>
              {owed.length > 0 && firstDue ? (
                <>
                  <b>
                    {owed.length} {owed.length === 1 ? "complaint needs" : "complaints need"} proof.
                  </b>{" "}
                  The first is due <b>{formatIST(firstDue)}</b>.{" "}
                </>
              ) : null}
              Phone company complaints about client calls. Proof due in 7 days.
            </>
          )
        }
      />

      <Section panel title="Complaints">
        {complaints.isLoading ? (
          <Skeleton rows={4} label="Loading complaints" />
        ) : owed.length > 0 ? (
          <ul aria-label="Call complaints" className="divide-y divide-line">
            {owed.map((c) => (
              <ComplaintRow key={c.id} complaint={c} now={now} />
            ))}
          </ul>
        ) : complaints.data ? (
          <EmptyState message={answered.length > 0 ? "No complaint needs proof." : "No complaints."} />
        ) : (
          <ProblemNotice error={complaints.error} onRetry={() => void complaints.refetch()} />
        )}
      </Section>

      {answered.length > 0 && (
        <FoldPanel id="answered" title="Answered" aside={answered.length} hint="Proof sent, or closed." defaultOpen={false}>
          <ul aria-label="Answered complaints" className="divide-y divide-line">
            {answered.map((c) => (
              <ComplaintRow key={c.id} complaint={c} now={now} />
            ))}
          </ul>
        </FoldPanel>
      )}

      {setUp.allowed && <CallbackAddress />}
    </PageStack>
  );
}

function ComplaintRow({ complaint, now }: { complaint: AdminComplaint; now: number }) {
  const [open, setOpen] = useState(false);
  const status = lookup(STATUS, complaint.status) ?? { label: complaint.status, tone: "neutral" as const };
  const tone = dueTone(complaint, now);
  const detailId = `complaint-${complaint.id}`;
  return (
    <li className="py-3.5 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2 text-body font-semibold text-ink">
            <span className="[overflow-wrap:anywhere]">{complaint.tenant_name ?? complaint.tenant_id}</span>
            <StatusPill tone={status.tone}>{status.label}</StatusPill>
            {AWAITING_PROOF.has(complaint.status) && (
              <StatusPill tone={tone}>{`Due ${formatIST(complaint.proof_due_at)}`}</StatusPill>
            )}
          </p>
          <p className="mt-0.5 text-meta text-ink-muted">
            <span className="font-mono">{complaint.reference_id}</span> · from{" "}
            <span className="font-mono">{complaint.from_number}</span> to{" "}
            <span className="font-mono">{complaint.to_number}</span>
            {complaint.call_date ? ` · called ${formatISTDate(complaint.call_date) ?? complaint.call_date}` : ""}
          </p>
          {complaint.rejection_reason && (
            <p className="mt-1 text-meta text-danger">Refused: {complaint.rejection_reason}</p>
          )}
        </div>
        <button
          type="button"
          className={SECONDARY_BUTTON_SM}
          aria-expanded={open}
          aria-controls={detailId}
          onClick={() => setOpen((was) => !was)}
        >
          {open ? "Close" : "Open"}
        </button>
      </div>
      {open && (
        <div id={detailId} className="mt-4 space-y-5 rounded-card bg-surface-muted/60 px-4 py-4 sm:px-5">
          <ComplaintDetail complaint={complaint} />
        </div>
      )}
    </li>
  );
}

function ComplaintDetail({ complaint }: { complaint: AdminComplaint }) {
  const detail = useAdminComplaint(complaint.id);
  if (detail.isLoading) return <Skeleton rows={3} label="Reading the consent on file" />;
  if (!detail.data) return <ProblemNotice error={detail.error} onRetry={() => void detail.refetch()} />;
  const consent = detail.data.consent;
  return (
    <>
      <div>
        <h3 className="text-body font-semibold text-ink">Consent on file for this number</h3>
        {complaint.category && <p className="mt-0.5 text-meta text-ink-muted">Complaint: {complaint.category}</p>}
        {consent.length === 0 ? (
          <p className="mt-2 text-meta text-ink-muted">
            Nothing recorded here. Ask the client for their own record of the opt-in.
          </p>
        ) : (
          <ul aria-label="Consent on file" className="mt-2 divide-y divide-line border-y border-line">
            {consent.map((e, i) => (
              <li key={`${e.captured_at}-${i}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-meta">
                <span className="text-ink">{formatIST(e.captured_at)}</span>
                <span className="text-ink-muted">
                  {e.status} · {e.purpose} · {e.source ?? "source not recorded"}
                </span>
                {e.in_window && <StatusPill tone="ok">Inside 6 months</StatusPill>}
              </li>
            ))}
          </ul>
        )}
      </div>
      {AWAITING_PROOF.has(complaint.status) && <ProofUpload complaintId={complaint.id} />}
    </>
  );
}

function ProofUpload({ complaintId }: { complaintId: string }) {
  const send = useSendComplaintProof();
  const feedback = useActionFeedback(send, { errorDisplay: "inline", successToast: "Proof sent" });
  const [file, setFile] = useState<File | null>(null);
  useEffect(() => {
    if (feedback.status === "success") setFile(null);
  }, [feedback.status]);
  return (
    <div className="space-y-3">
      <FileDrop
        label="Proof"
        hint="One PDF, PNG or JPEG, up to 10 MB: the client's logo, the date they agreed, their number."
        accept={PROOF_ACCEPT}
        maxBytes={PROOF_MAX_BYTES}
        disabled={feedback.status === "pending"}
        onFiles={(picked) => setFile(picked[0] ?? null)}
        files={file ? [file] : []}
        onRemove={() => setFile(null)}
      />
      {send.error ? <ProblemNotice error={send.error} /> : null}
      <div className="flex justify-end">
        <ActionButton
          status={feedback.status}
          disabled={!file}
          pendingLabel="Sending…"
          onClick={() => file && feedback.run({ complaintId, file })}
        >
          Send proof
        </ActionButton>
      </div>
    </div>
  );
}

function CallbackAddress() {
  const show = useShowComplaintAddress();
  const feedback = useActionFeedback(show, { errorDisplay: "inline" });
  const address = show.data?.address;
  return (
    // Done once for a carrier, so it stays folded under the work.
    <FoldPanel
      id="set-up"
      title="Set up"
      hint="Paste this on the phone company's complaints dashboard."
      defaultOpen={false}
    >
      {address ? (
        <SettingRows>
          <SettingRow
            label="Callback address"
            info="It holds our callback key. Paste it on the phone company's complaints dashboard as the UCC callback URL, and nowhere else."
            value={<MonoValue>{address}</MonoValue>}
            action={<CopyButton value={address} label="Copy callback address" />}
          />
        </SettingRows>
      ) : (
        <ActionButton variant="secondary" status={feedback.status} pendingLabel="Showing…" onClick={() => feedback.run()}>
          Show the callback address
        </ActionButton>
      )}
      {show.error ? <ProblemNotice error={show.error} /> : null}
    </FoldPanel>
  );
}
