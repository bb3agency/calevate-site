"use client";

/**
 * ONE CLIENT'S DOCUMENTS (D-1117): exactly what leaves this platform and to whom, who sent it (they
 * go by themselves where they can, D-1134), and the press that sends it. Where the phone company takes none by request, the same values to type
 * there, and a place to record what became of it.
 */

import Link from "next/link";
import { useState } from "react";

import type { AdminAccess } from "@/app/admin/access";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Drawer } from "@/components/console/drawer";
import { CopyButton } from "@/components/interior/copy-button";
import {
  Disclosure,
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  NoticeBox,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatIST,
} from "@/components/ui";
import { KycViewerBlockedError, openKycDocument } from "@/lib/api/kycReview";
import {
  useJourneyDetail,
  useRecordPapers,
  useSendPapers,
  useTellClients,
  type CertificateKind,
  type ClientJourney,
  type JourneyDetail,
  type NumberEngine,
  type RecordApplication,
} from "@/lib/api/newNumbers";
import { lookup } from "@/lib/lookup";
import { useUnsavedGuard } from "@/lib/useUnsavedGuard";

const KIND: Record<string, string> = {
  gst: "GST certificate",
  incorporation: "Certificate of Incorporation",
  udyam: "Udyam certificate",
};
const CERTIFICATE: Record<CertificateKind, string> = {
  registration: "Incorporation or Udyam certificate",
  gst: "GST certificate",
};
const STATE: Record<NonNullable<ClientJourney["application"]>["status"], string> = {
  none: "Not sent.",
  sending: "Sent, no answer yet. Check before resending.",
  submitted: "Being checked.",
  accepted: "Accepted.",
  rejected: "Turned down.",
  suspended: "Suspended. Only the phone company can lift it.",
  expired: "Lapsed. Send it again.",
  unknown: "Unknown state. Check at the phone company.",
};

export function PapersDrawer({
  tenantId,
  name,
  engine,
  write,
  onClose,
}: {
  tenantId: string;
  /** The client's name where the list knows it; a client opened by address is read first. */
  name: string | undefined;
  engine: NumberEngine | null;
  write: AdminAccess;
  onClose: () => void;
}) {
  const detail = useJourneyDetail(tenantId, engine);
  const client = name ?? detail.data?.journey.client;
  return (
    <Drawer open onClose={onClose} title="Documents" description={client && `For ${client}.`}>
      {detail.error && !detail.data ? (
        <ProblemNotice error={detail.error} onRetry={() => void detail.refetch()} />
      ) : !detail.data || !engine ? (
        <Skeleton rows={5} label="Reading the documents" />
      ) : (
        <Papers
          detail={detail.data}
          engine={detail.data.journey.engine ?? engine}
          write={write}
          onClose={onClose}
        />
      )}
    </Drawer>
  );
}

function Papers({
  detail,
  engine,
  write,
  onClose,
}: {
  detail: JourneyDetail;
  engine: NumberEngine;
  write: AdminAccess;
  onClose: () => void;
}) {
  const client = detail.journey;
  const to = client.account_label ?? "the phone company";
  const open = client.can_send;
  const missing = detail.wanted.filter((paper) => !paper.on_file);
  const blocked = missing.some((paper) => paper.must);
  const send = useSendPapers(client.tenant_id);
  const feedback = useActionFeedback(send, {
    errorDisplay: "inline",
    successToast: `Sent to ${to}`,
    successDescription: "Their answer shows on the list.",
  });
  return (
    <div className="space-y-8">
      {client.application && <Standing application={client.application} to={to} />}
      {client.application === null && !open && (
        <NoticeBox
          tone="warn"
          title="This business is not verified yet"
          action={
            <Link href={`/admin/tenants/${client.tenant_id}/kyc`} className={SECONDARY_BUTTON_SM}>
              Open its verification
            </Link>
          }
        >
          <p className="mt-1">Its documents can be sent once it is.</p>
        </NoticeBox>
      )}

      {detail.carrier_account && <OwnAccount account={detail.carrier_account} to={to} />}

      <section aria-labelledby="papers-what" className="space-y-3">
        <h3 id="papers-what" className="text-body font-semibold text-ink">
          {client.sends ? `What ${to} gets` : `What to give ${to}`}
        </h3>
        <dl className="divide-y divide-line border-y border-line">
          <Value label="Business" value={detail.legal_name} />
          {detail.gstin && <Value label="GST number" value={detail.gstin} />}
          {detail.owner_name && <Value label="Owner" value={detail.owner_name} />}
        </dl>
        <Files tenantId={client.tenant_id} papers={detail.papers} />
        {open && missing.length > 0 && (
          <p className="text-body text-ink-muted">
            {to} also asks for: {missing.map((paper) => CERTIFICATE[paper.certificate]).join(", ")}.
          </p>
        )}
      </section>

      {open && client.sends && (
        <div className="space-y-3">
          <ActionButton
            className="max-sm:w-full max-sm:justify-center"
            status={feedback.status}
            pendingLabel="Sending…"
            successLabel="Sent"
            disabled={!write.allowed || blocked || detail.papers.length === 0}
            onClick={() => send.mutate(engine, { onSuccess: onClose })}
          >
            Send to {to}
          </ActionButton>
          <p className={FIELD_HINT}>The documents leave WHYB Voice and go to {to} only.</p>
          <ProblemNotice error={send.error} />
        </div>
      )}

      {/* A certificate is asked for before there is a number; with one, the client's turn is it. */}
      {open && client.new_numbers.length === 0 && (
        <AskForPaper
          client={client}
          missing={missing[0]?.certificate ?? "registration"}
          engine={engine}
          write={write}
          onClose={onClose}
        />
      )}

      {client.sends ? (
        <Disclosure title={`I filed it at ${to} myself`}>
          <RecordForm client={client} engine={engine} write={write} onClose={onClose} />
        </Disclosure>
      ) : (
        <section aria-labelledby="papers-record" className="space-y-3">
          <h3 id="papers-record" className="text-body font-semibold text-ink">
            What {to} said
          </h3>
          <RecordForm client={client} engine={engine} write={write} onClose={onClose} />
        </section>
      )}
    </div>
  );
}

/** Who sent it: nobody pressed, one of us did, or one of us filed it there and said so here. */
function sentBy(application: NonNullable<ClientJourney["application"]>): string {
  if (application.by_itself) return "Sent by itself";
  return application.by_hand ? "Filed by hand" : "Sent by one of us";
}

function Standing({
  application,
  to,
}: {
  application: NonNullable<ClientJourney["application"]>;
  to: string;
}) {
  const bad = application.status === "rejected" || application.status === "suspended";
  return (
    <NoticeBox tone={bad ? "stop" : application.status === "accepted" ? "ok" : "neutral"} title={STATE[application.status]}>
      {application.reason && (
        <p className="mt-1 [overflow-wrap:anywhere]">
          {to}: {application.reason}
        </p>
      )}
      <p className="mt-1">
        {sentBy(application)} {formatIST(application.sent_at)}
        {application.checked_at && `, read ${formatIST(application.checked_at)}`}.
      </p>
      {application.reference && (
        <p className="mt-1 flex flex-wrap items-center gap-2 font-mono text-meta [overflow-wrap:anywhere]">
          {application.reference}
          <CopyButton value={application.reference} label="Copy the reference" />
        </p>
      )}
    </NoticeBox>
  );
}

const ACCOUNT_STATE: Record<NonNullable<JourneyDetail["carrier_account"]>["status"], string> = {
  active: "In use",
  missing: "Missing. Made again with the next filing.",
  closed: "Closed with the client's account",
};

/** The client's own sub-account at the phone company (D-1126). Operators only. */
function OwnAccount({
  account,
  to,
}: {
  account: NonNullable<JourneyDetail["carrier_account"]>;
  to: string;
}) {
  return (
    <section aria-labelledby="papers-account" className="space-y-3">
      <h3 id="papers-account" className="text-body font-semibold text-ink">
        Its own account at {to}
      </h3>
      <dl className="divide-y divide-line border-y border-line">
        <Value label="Sub-account" value={account.reference} />
      </dl>
      <p className="text-body text-ink-muted">{ACCOUNT_STATE[account.status]}</p>
    </section>
  );
}

function Value({ label, value }: { label: string; value: string | null }) {
  return (
    <div className="flex items-center justify-between gap-4 py-2.5">
      <div className="min-w-0">
        <dt className="text-meta text-ink-muted">{label}</dt>
        <dd className="text-body text-ink [overflow-wrap:anywhere]">{value ?? "Not on file"}</dd>
      </div>
      {value && <CopyButton value={value} label={`Copy ${label.toLowerCase()}`} />}
    </div>
  );
}

function Files({ tenantId, papers }: { tenantId: string; papers: JourneyDetail["papers"] }) {
  const [opening, setOpening] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  if (papers.length === 0) {
    return <p className="text-body text-ink-muted">No certificate on file.</p>;
  }
  return (
    <>
      <ul className="space-y-2">
        {papers.map((paper) => (
          <li key={paper.id} className="flex flex-wrap items-center justify-between gap-3">
            <span className="min-w-0 text-body text-ink [overflow-wrap:anywhere]">
              {lookup(KIND, paper.kind) ?? paper.kind}
            </span>
            <button
              type="button"
              className={SECONDARY_BUTTON_SM}
              disabled={opening === paper.id}
              aria-label={`Open the ${lookup(KIND, paper.kind) ?? "certificate"}`}
              onClick={() => {
                setOpening(paper.id);
                setError(null);
                openKycDocument(tenantId, paper.id)
                  .catch((problem: unknown) => setError(problem))
                  .finally(() => setOpening(null));
              }}
            >
              Open
            </button>
          </li>
        ))}
      </ul>
      {error instanceof KycViewerBlockedError ? (
        <p role="alert" className="text-body text-danger">
          {error.message}
        </p>
      ) : (
        <ProblemNotice error={error} />
      )}
    </>
  );
}

function AskForPaper({
  client,
  missing,
  engine,
  write,
  onClose,
}: {
  client: ClientJourney;
  missing: CertificateKind;
  engine: NumberEngine;
  write: AdminAccess;
  onClose: () => void;
}) {
  const tell = useTellClients();
  const feedback = useActionFeedback(tell, {
    errorDisplay: "inline",
    successToast: `Asked ${client.client}`,
  });
  const [certificate, setCertificate] = useState<CertificateKind>(missing);
  const [note, setNote] = useState("");
  useUnsavedGuard(note.trim() !== "" && feedback.status !== "success");
  return (
    <Disclosure title="Ask the client for a certificate">
      <div className="space-y-4">
        <label className="block">
          <span className={FIELD_LABEL}>Which one</span>
          <select
            className={FIELD}
            value={certificate}
            onChange={(event) => setCertificate(event.target.value as CertificateKind)}
          >
            <option value="registration">{CERTIFICATE.registration}</option>
            <option value="gst">{CERTIFICATE.gst}</option>
          </select>
        </label>
        <label className="block">
          <span className={FIELD_LABEL}>Why (shown to the client)</span>
          <textarea
            className={FIELD}
            rows={2}
            maxLength={500}
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
        </label>
        <ActionButton
          variant="secondary"
          status={feedback.status}
          pendingLabel="Asking…"
          disabled={!write.allowed}
          onClick={() =>
            tell.mutate(
              { tenant_ids: [client.tenant_id], engine, certificate, note: note.trim() || null },
              { onSuccess: onClose },
            )
          }
        >
          Ask {client.client}
        </ActionButton>
        <ProblemNotice error={tell.error} />
      </div>
    </Disclosure>
  );
}

const RESULT: { value: RecordApplication["status"]; label: string }[] = [
  { value: "submitted", label: "Filed, waiting" },
  { value: "accepted", label: "Accepted" },
  { value: "rejected", label: "Turned down" },
];

function RecordForm({
  client,
  engine,
  write,
  onClose,
}: {
  client: ClientJourney;
  engine: NumberEngine;
  write: AdminAccess;
  onClose: () => void;
}) {
  const record = useRecordPapers(client.tenant_id);
  const feedback = useActionFeedback(record, { errorDisplay: "inline", successToast: "Recorded" });
  const [status, setStatus] = useState<RecordApplication["status"]>("accepted");
  const [reference, setReference] = useState(client.application?.reference ?? "");
  const [reason, setReason] = useState("");
  useUnsavedGuard(
    (reference !== (client.application?.reference ?? "") || reason.trim() !== "") &&
      feedback.status !== "success",
  );
  // A number is rented under this id where the account takes applications by request.
  const needed = client.sends && status === "accepted";
  return (
    <form
      noValidate
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        record.mutate(
          {
            engine,
            status,
            reference: reference.trim() || null,
            reason: status === "rejected" ? reason.trim() || null : null,
          },
          { onSuccess: onClose },
        );
      }}
    >
      <label className="block">
        <span className={FIELD_LABEL}>Result</span>
        <select
          className={FIELD}
          value={status}
          onChange={(event) => {
            const chosen = RESULT.find((one) => one.value === event.target.value);
            if (chosen) setStatus(chosen.value);
          }}
        >
          {RESULT.map((one) => (
            <option key={one.value} value={one.value}>
              {one.label}
            </option>
          ))}
        </select>
      </label>
      <label className="block">
        <span className={FIELD_LABEL}>{needed ? "Its id there" : "Its id there (optional)"}</span>
        <input
          className={`${FIELD} font-mono`}
          value={reference}
          maxLength={128}
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          onChange={(event) => setReference(event.target.value)}
        />
      </label>
      {status === "rejected" && (
        <label className="block">
          <span className={FIELD_LABEL}>What they said</span>
          <textarea
            className={FIELD}
            rows={2}
            maxLength={1000}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </label>
      )}
      <ActionButton
        type="submit"
        variant={client.sends ? "secondary" : undefined}
        status={feedback.status}
        pendingLabel="Saving…"
        successLabel="Recorded"
        disabled={!write.allowed || (needed && !reference.trim())}
      >
        Record it
      </ActionButton>
      <ProblemNotice error={record.error} />
    </form>
  );
}
