"use client";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { PanelSections, Panel } from "@/components/console/panel";
import { Section } from "@/components/console/section";
import { StatusPill } from "@/components/console/statusPill";
import { useState, type ReactNode } from "react";

import { FIELD, FIELD_HINT, FIELD_LABEL, NoticeBox, ProblemNotice, SECONDARY_BUTTON, Skeleton, formatIST } from "@/components/ui";
import type { AdminAccess } from "@/app/admin/access";
import { KYC_STATUS_COPY, isKnownKycStatus } from "@/lib/api/kyc";
import { lookup } from "@/lib/lookup";
import {
  KycViewerBlockedError,
  openKycDocument,
  useAdminTenantKyc,
  useReviewKyc,
  useSetDigiLockerRequirement,
  type AdminKyc,
} from "@/lib/api/kycReview";

import { FoldedPanel } from "../FoldedPanel";

const ID_TYPE_LABEL: Record<string, string> = { aadhaar: "Aadhaar", pan: "PAN" };
const KIND_LABEL: Record<string, string> = {
  gst: "GST certificate",
  incorporation: "Certificate of Incorporation",
  udyam: "Udyam certificate",
  aadhaar: "Aadhaar copy (no longer accepted)",
  pan_card: "PAN card",
};

/** The Income Tax Department's free "Verify Your PAN" service (D-696). */
export const VERIFY_PAN_URL = "https://eportal.incometax.gov.in/iec/foservices/#/pre-login/verifyYourPAN";

/**
 * D-692 review: the client's declared details, the files on record, approve or reject, and
 * "require DigiLocker". A document review is approved only after the reviewer has matched the
 * PAN, name and date of birth at Income Tax and ticked that it matched (D-696). The owner's ID file is deleted by the server the moment a decision
 * is recorded, so the reviewer opens it before deciding.
 */
export function KycReviewPanel({ tenantId, access }: { tenantId: string; access: AdminAccess }) {
  const kyc = useAdminTenantKyc(tenantId);
  if (kyc.error)
    return (
      <Panel>
        <ProblemNotice error={kyc.error} onRetry={() => void kyc.refetch()} />
      </Panel>
    );
  if (!kyc.data)
    return (
      <Panel>
        <Skeleton rows={6} label="Loading the verification review" />
      </Panel>
    );
  return <ReviewCard tenantId={tenantId} record={kyc.data} access={access} />;
}

/** "Require DigiLocker", beside the review. Says nothing while unread: the review says why. */
export function DigiLockerPanel({ tenantId, access }: { tenantId: string; access: AdminAccess }) {
  const kyc = useAdminTenantKyc(tenantId);
  if (!kyc.data) return null;
  return <DigiLockerCard tenantId={tenantId} record={kyc.data} access={access} />;
}

/** The client has sent their papers and nobody here has answered. */
export function awaitsDecision(record: AdminKyc): boolean {
  return record.status === "submitted" || record.status === "in_review";
}

/** The status as the KYC page's own pill names it; a status this build does not know, as itself. */
function kycStatusLabel(status: string | null): string {
  if (status === null) return "Nothing on file";
  return isKnownKycStatus(status) ? KYC_STATUS_COPY[status].label : status;
}

function ReviewCard({ tenantId, record, access }: { tenantId: string; record: AdminKyc; access: AdminAccess }) {
  const review = useReviewKyc(tenantId);
  const reviewFeedback = useActionFeedback(review, { errorDisplay: "inline" });
  // One mutation behind two buttons: only the decision that was sent wears its state.
  const reviewStatus = (decision: "approve" | "reject") =>
    review.variables?.decision === decision ? reviewFeedback.status : "idle";
  const [documentRef, setDocumentRef] = useState("");
  const [reason, setReason] = useState("");
  const [panChecked, setPanChecked] = useState(false);
  const [opening, setOpening] = useState<string | null>(null);
  const [openError, setOpenError] = useState<unknown>(null);
  const waiting = awaitsDecision(record);
  const known = record.status !== null && isKnownKycStatus(record.status) ? KYC_STATUS_COPY[record.status] : null;
  const business = record.documents.find((document) => document.slot === "business");
  const documentReview = record.kyc_path === "manual";

  return (
    <Section panel headingLevel={3} title="Verification review">
      <PanelSections>
      <dl className="grid grid-cols-2 gap-x-4 gap-y-3 text-body sm:grid-cols-3">
        <Fact
          label="Status"
          value={<StatusPill tone={known?.tone ?? "neutral"}>{kycStatusLabel(record.status)}</StatusPill>}
        />
        <Fact label="Path" value={record.kyc_path === "digilocker" ? "DigiLocker" : record.kyc_path === "manual" ? "Document review" : "—"} />
        <Fact label="Legal name" value={record.legal_business_name ?? "—"} />
        <Fact label="GST" value={record.gst_registered === null ? "—" : record.gst_registered ? `Yes, ${record.gstin ?? ""}` : "No"} />
        <Fact label="Owner" value={record.owner_name ?? "—"} />
        <Fact
          label="Owner ID"
          value={record.owner_id_type ? `${lookup(ID_TYPE_LABEL, record.owner_id_type) ?? record.owner_id_type} ${record.owner_id_masked ?? ""}` : "—"}
        />
        {record.owner_pan_checked && (
          <Fact
            label="PAN check"
            value={[
              "PAN details matched at Income Tax",
              record.owner_pan_checked_by && `checked by ${record.owner_pan_checked_by}`,
              record.owner_pan_checked_at && `on ${formatIST(record.owner_pan_checked_at)}`,
            ]
              .filter(Boolean)
              .join(", ")}
          />
        )}
        {record.verified_name && (
          <Fact
            label="DigiLocker name"
            tone={record.name_match === false ? "danger" : undefined}
            value={`${record.verified_name}${record.name_match === false ? " — does not match the owner" : record.name_match ? " — matches" : ""}`}
          />
        )}
        <Fact
          label="Pledge"
          value={
            record.pledge_accepted_version === null
              ? "Not accepted"
              : record.pledge_accepted_version === record.pledge_current_version
                ? `Accepted (version ${record.pledge_accepted_version})`
                : `Outdated (version ${record.pledge_accepted_version} of ${record.pledge_current_version})`
          }
        />
      </dl>

      <div>
      <h4 className="text-body font-semibold text-ink">Files</h4>
      {record.documents.length === 0 ? (
        <p className="text-body text-ink-muted">No files on record.</p>
      ) : (
        <ul className="mt-1 space-y-1 text-body">
          {record.documents.map((document) => (
            <li key={document.id} className="flex flex-wrap items-center gap-2">
              <span>{lookup(KIND_LABEL, document.kind) ?? document.kind}</span>
              {document.held ? (
                <button
                  type="button"
                  className={SECONDARY_BUTTON}
                  disabled={opening === document.id}
                  onClick={() => {
                    setOpening(document.id);
                    setOpenError(null);
                    openKycDocument(tenantId, document.id)
                      .catch((error: unknown) => setOpenError(error))
                      .finally(() => setOpening(null));
                  }}
                >
                  Open
                </button>
              ) : (
                <span className="text-ink-muted">deleted after review</span>
              )}
            </li>
          ))}
        </ul>
      )}
      {openError instanceof KycViewerBlockedError ? (
        <p role="alert" className="mt-2 text-body text-danger">
          {openError.message}
        </p>
      ) : (
        <ProblemNotice error={openError} />
      )}
      </div>

      {waiting && (
        <div className="space-y-3">
          {documentReview && (
            <NoticeBox tone="neutral" title="Check the PAN at Income Tax before approving">
              <ol className="mt-1 list-decimal space-y-1 pl-5">
                <li>Open the PAN card file and read the PAN, the full name and the date of birth.</li>
                <li>
                  Enter them at{" "}
                  <a href={VERIFY_PAN_URL} target="_blank" rel="noopener noreferrer" className="underline">
                    Income Tax: Verify Your PAN
                  </a>{" "}
                  with your own mobile number, and type the OTP it sends. One mobile can check at most 5 PANs a day.
                </li>
                <li>Approve only if it says the details match. If they do not, reject and say which detail differs.</li>
              </ol>
              <p className="mt-1">We store only that the details matched, who checked and when; never the date of birth.</p>
            </NoticeBox>
          )}
          {business && business.kind !== "gst" && (
            <label className="block">
              <span className={FIELD_LABEL}>Registry number checked (CIN, LLPIN or Udyam)</span>
              {/* A registry identifier, not a word: a phone keyboard would autocorrect and
                  lower-case it, and autofill would offer unrelated history. */}
              <input
                className={FIELD}
                value={documentRef}
                onChange={(event) => setDocumentRef(event.target.value)}
                autoComplete="off"
                autoCapitalize="characters"
                autoCorrect="off"
                spellCheck={false}
              />
            </label>
          )}
          {documentReview && (
            <label className="flex items-start gap-2 text-body text-ink">
              <input
                type="checkbox"
                className="mt-1"
                checked={panChecked}
                onChange={(event) => setPanChecked(event.target.checked)}
              />
              <span>PAN details matched at Income Tax (PAN, full name and date of birth)</span>
            </label>
          )}
          <label className="block">
            <span className={FIELD_LABEL}>Reason (required to reject; shown to the client)</span>
            <textarea className={FIELD} value={reason} onChange={(event) => setReason(event.target.value)} rows={2} />
          </label>
          <div className="flex flex-wrap gap-2">
            <ActionButton
              status={reviewStatus("approve")}
              successLabel="Approved"
              disabled={!access.allowed || (documentReview && !panChecked)}
              waitingFor={
                review.isPending && review.variables?.decision !== "approve" ? "Waiting for the rejection to save." : null
              }
              onClick={() =>
                review.mutate({
                  decision: "approve",
                  document_ref: documentRef.trim() || null,
                  reason: null,
                  pan_checked: documentReview && panChecked,
                })
              }
            >
              Approve
            </ActionButton>
            <ActionButton
              variant="secondary"
              status={reviewStatus("reject")}
              successLabel="Rejected"
              disabled={!access.allowed || !reason.trim()}
              waitingFor={
                review.isPending && review.variables?.decision !== "reject" ? "Waiting for the approval to save." : null
              }
              onClick={() => review.mutate({ decision: "reject", document_ref: null, reason: reason.trim(), pan_checked: false })}
            >
              Reject
            </ActionButton>
          </div>
          <p className={FIELD_HINT}>Either decision deletes the owner&apos;s ID file.</p>
          {access.reason && <p className="text-body text-ink-muted">{access.reason}</p>}
          <ProblemNotice error={review.error} />
        </div>
      )}
      </PanelSections>
    </Section>
  );
}

function DigiLockerCard({ tenantId, record, access }: { tenantId: string; record: AdminKyc; access: AdminAccess }) {
  const set = useSetDigiLockerRequirement(tenantId);
  const setFeedback = useActionFeedback(set, { errorDisplay: "inline" });
  const [reason, setReason] = useState("");
  return (
    <FoldedPanel
      title="Require DigiLocker"
      subtitle={!record.digilocker_required ? "Off" : record.digilocker_outstanding ? "On, waiting for the client" : "On, done"}
      defaultOpen={record.digilocker_required && record.digilocker_outstanding}
    >
      <p className="text-body text-ink">
        Pauses outgoing calls until they finish DigiLocker. Incoming calls carry on.
      </p>
      {record.digilocker_required ? (
        <div className="mt-3 space-y-2">
          <p className="text-body text-ink">
            Required{record.digilocker_required_reason ? `: ${record.digilocker_required_reason}` : ""}.{" "}
            {record.digilocker_outstanding ? "Not done yet. Outgoing calls paused." : "Completed."}
          </p>
          <ActionButton
            variant="secondary"
            status={setFeedback.status}
            successLabel="Stopped"
            disabled={!access.allowed}
            onClick={() => set.mutate({ required: false, reason: null })}
          >
            Stop requiring DigiLocker
          </ActionButton>
        </div>
      ) : (
        <div className="mt-3 space-y-2">
          <label className="block">
            <span className={FIELD_LABEL}>Why</span>
            <input className={FIELD} value={reason} onChange={(event) => setReason(event.target.value)} maxLength={500} />
          </label>
          <ActionButton
            variant="secondary"
            status={setFeedback.status}
            successLabel="Required"
            disabled={!access.allowed || !reason.trim()}
            onClick={() => set.mutate({ required: true, reason: reason.trim() })}
          >
            Require DigiLocker
          </ActionButton>
        </div>
      )}
      <ProblemNotice error={set.error} />
    </FoldedPanel>
  );
}

function Fact({ label, value, tone }: { label: string; value: ReactNode; tone?: "danger" }) {
  return (
    <div className="min-w-0">
      <dt className="text-meta text-ink-muted">{label}</dt>
      <dd className={`mt-0.5 [overflow-wrap:anywhere] ${tone === "danger" ? "font-semibold text-danger" : "text-ink"}`}>{value}</dd>
    </div>
  );
}
