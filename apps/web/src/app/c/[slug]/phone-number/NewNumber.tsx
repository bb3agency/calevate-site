"use client";

/**
 * YOUR NEW NUMBER (D-1117): the one thing this business has to do next on the way to a number in
 * its own name, or that there is nothing to do. One sentence and one button a step; the server
 * says which step, and who is checking what is never named here (D-679).
 */

import Link from "next/link";
import { useState, type ReactNode } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { ConfirmDialog } from "@/components/confirmDialog";
import { Section } from "@/components/console/section";
import { FileDrop } from "@/components/fileDrop";
import {
  FIELD,
  FIELD_LABEL,
  NoticeBox,
  PRIMARY_BUTTON,
  ProblemNotice,
  RestrictionNote,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatPhone,
} from "@/components/ui";
import { useForwarding, useChangeLine, type ForwardedLine } from "@/lib/api/forwarding";
import { useActAccess, useWriteAccess } from "@/lib/api/hooks";
import {
  useAskForNumber,
  useCallersTold,
  type CertificateKind,
  type NewNumber,
} from "@/lib/api/newNumbers";
import { useClientRealm } from "@/lib/api/session";
import {
  ACCEPT_ATTRIBUTE,
  KYC_FILE_HINT,
  fileProblem,
  useUploadKycDocument,
} from "@/lib/api/verifyBusiness";
import { EXISTING_SECTION } from "@/lib/phoneNumbersSection";

const FULL = "w-full justify-center sm:w-auto";

/** Steps as the business counts them: its papers, the approval, the number, its callers. */
const PLACE: Record<Exclude<NewNumber["step"], "not_started" | "done" | "waiting">, number> = {
  business: 1,
  certificate: 1,
  choose: 3,
  confirm: 3,
  line: 3,
  callers: 4,
};

export function NewNumberTask({ task }: { task: NewNumber }) {
  if (task.step === "not_started" || task.step === "done") return null;
  const place = task.step === "waiting" ? (task.e164 ? 3 : 2) : PLACE[task.step];
  return (
    <Section panel title="Your new number">
      <div className="space-y-4">
        <p className="text-meta tabular-nums text-ink-muted">Step {place} of 4</p>
        {/* First: it says why we ask, which the form below it does not. */}
        <FromUs note={task.note} />
        <Body task={task} />
      </div>
    </Section>
  );
}

/** What we wrote to this business about its step. */
function FromUs({ note }: { note: string | null }) {
  if (!note) return null;
  return (
    <NoticeBox tone="neutral" title="From us">
      <p className="mt-1 whitespace-pre-line">{note}</p>
    </NoticeBox>
  );
}

/** The task's words for the screen that does it itself: our note, and that the old number stays. */
export function NewNumberWords({ task }: { task: NewNumber }) {
  return (
    <>
      <KeepsWorking numbers={task.old_numbers} />
      <FromUs note={task.note} />
    </>
  );
}

/**
 * Is getting the number done on the buying screen (`OwnNumbersJourney`) now? Where a business buys
 * its own, its papers being checked and its choice of number are steps of that screen, so the task
 * is not drawn beside it saying less.
 */
export function doneByBuying(task: NewNumber): boolean {
  return task.e164 === null && (task.step === "waiting" || task.step === "choose");
}

function Body({ task }: { task: NewNumber }) {
  const { session, href } = useClientRealm();
  const verify = `/c/${session.orgSlug}/verify-business`;
  switch (task.step) {
    case "business":
      return (
        <Says
          lead="We rent it in your name, so we check your business first."
          action={
            <Link href={href(verify)} className={`${PRIMARY_BUTTON} ${FULL}`}>
              Verify your business
            </Link>
          }
        >
          <KeepsWorking numbers={task.old_numbers} />
        </Says>
      );
    case "certificate":
      return <Certificate wanted={task.certificate ?? "registration"} />;
    case "confirm":
      return (
        <Says
          number={task.e164}
          lead="Confirm it, so your agents can call from it."
          action={
            <Link href={href(`${verify}#calling-numbers`)} className={`${PRIMARY_BUTTON} ${FULL}`}>
              Confirm it
            </Link>
          }
        >
          <KeepsWorking numbers={task.old_numbers} />
        </Says>
      );
    case "line":
      return (
        <Says
          number={task.e164}
          lead="Nobody answers it yet."
          action={
            <Link href={href(`/c/${session.orgSlug}/inbound`)} className={`${PRIMARY_BUTTON} ${FULL}`}>
              Choose who answers
            </Link>
          }
        />
      );
    case "callers":
      return <Callers task={task} />;
    default:
      return task.e164 ? (
        <Says number={task.e164} lead="It is yours. We will write when it starts answering.">
          {task.old_numbers.length > 0 && (
            <p className="text-body text-ink-muted">
              Keep giving people {oldOnes(task.old_numbers, "your old numbers")} until then.
            </p>
          )}
        </Says>
      ) : (
        <Says lead="We are getting it for you. Nothing to do now.">
          <KeepsWorking numbers={task.old_numbers} />
        </Says>
      );
  }
}

function Says({
  number,
  lead,
  action,
  children,
}: {
  number?: string | null;
  lead: string;
  action?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className="space-y-3">
      {number && <p className="font-mono text-heading tabular-nums text-ink">{formatPhone(number)}</p>}
      <p className="max-w-prose text-body text-ink">{lead}</p>
      {children}
      {action}
    </div>
  );
}

/** One old number by itself, more than one by `several`: the list below names them. */
function oldOnes(numbers: string[], several: string): string {
  return numbers.length === 1 ? formatPhone(numbers[0]!) : several;
}

function KeepsWorking({ numbers }: { numbers: string[] }) {
  if (numbers.length === 0) return null;
  return (
    <p className="text-body text-ink-muted">
      {oldOnes(numbers, "Your old numbers")} {numbers.length === 1 ? "keeps" : "keep"} working until
      the new one is ready.
    </p>
  );
}

const CERTIFICATE_LEAD: Record<CertificateKind, string> = {
  gst: "We need your GST certificate.",
  registration: "We need your company or Udyam certificate.",
};

function Certificate({ wanted }: { wanted: CertificateKind }) {
  const { session } = useClientRealm();
  const upload = useUploadKycDocument(session);
  useActionFeedback(upload, { errorDisplay: "inline", successToast: "Certificate sent" });
  const write = useActAccess(session, "org:manage", "compliance.kyc_documents", "send a certificate");
  const [kind, setKind] = useState<"incorporation" | "udyam">("incorporation");
  const [sending, setSending] = useState<{ file: File; percent: number | null } | null>(null);
  return (
    <div className="space-y-3">
      <p className="text-body text-ink">{CERTIFICATE_LEAD[wanted]}</p>
      {wanted === "registration" && (
        <label className="block max-w-xs">
          <span className={FIELD_LABEL}>Which one</span>
          <select
            className={FIELD}
            value={kind}
            onChange={(event) => setKind(event.target.value as typeof kind)}
          >
            <option value="incorporation">Certificate of Incorporation</option>
            <option value="udyam">Udyam certificate</option>
          </select>
        </label>
      )}
      <RestrictionNote reason={write.reason} />
      <FileDrop
        label="Choose the certificate"
        hint={KYC_FILE_HINT}
        accept={ACCEPT_ATTRIBUTE}
        validate={fileProblem}
        disabled={!write.allowed || sending !== null}
        sending={sending}
        onFiles={([file]) => {
          if (!file) return;
          setSending({ file, percent: 0 });
          void upload
            .mutateAsync({
              slot: "business_second",
              kind: wanted === "gst" ? "gst" : kind,
              file,
              onProgress: ({ loaded, total }) =>
                setSending({
                  file,
                  percent: total ? Math.min(100, Math.round((loaded / total) * 100)) : null,
                }),
            })
            .catch(() => undefined)
            .finally(() => setSending(null));
        }}
      />
      <ProblemNotice error={upload.error} />
    </div>
  );
}

/** The new number answers: send callers to it, then say so. Only then does the old one go. */
function Callers({ task }: { task: NewNumber }) {
  const { session } = useClientRealm();
  const told = useCallersTold(session);
  const feedback = useActionFeedback(told, {
    errorDisplay: "inline",
    successToast: "Thank you. We will stop the old number.",
  });
  const write = useWriteAccess(session, "org:manage", "say your callers have it");
  const forwarding = useForwarding(session);
  const [asking, setAsking] = useState(false);
  const still = task.forwarded.filter((line) => !line.reaches_new);
  const newId = forwarding.data?.whyb_numbers.find((n) => n.e164 === task.e164)?.id;
  return (
    <div className="space-y-4">
      <Says number={task.e164} lead="Your new number is answering. Send your callers to it." />
      {still.length > 0 && forwarding.error != null && (
        <ProblemNotice error={forwarding.error} onRetry={() => void forwarding.refetch()} />
      )}
      {still.length > 0 && forwarding.isLoading && <Skeleton rows={1} label="Loading your existing number" />}
      {still.length > 0 && newId && (
        <ul className="divide-y divide-line">
          {still.map((line) => {
            const own = forwarding.data?.lines.find((one) => one.id === line.id);
            return own ? <Forwarded key={line.id} line={own} newId={newId} canMove={write.allowed} /> : null;
          })}
        </ul>
      )}
      <p className="max-w-prose text-body text-ink-muted">
        Change it on your website, Google and your cards too.
      </p>
      <RestrictionNote reason={write.reason} />
      <ActionButton
        className={FULL}
        disabled={!write.allowed || still.length > 0}
        waitingFor={still.length > 0 ? "Move your existing number first." : null}
        onClick={() => {
          told.reset();
          setAsking(true);
        }}
      >
        My callers have it
      </ActionButton>
      {asking && (
        <ConfirmDialog
          title="Do your callers have the new number?"
          confirmLabel="Yes, they have it"
          pendingLabel="Saving…"
          status={feedback.status}
          error={told.error}
          onCancel={() => setAsking(false)}
          onConfirm={() => told.mutate(undefined, { onSuccess: () => setAsking(false) })}
        >
          <p>
            {oldOnes(task.old_numbers, "Your old numbers")} will stop soon after. People who still ring{" "}
            {task.old_numbers.length === 1 ? "it" : "them"} will not reach you.
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}

/** An existing number of this business that still rings the old one, or is not tested yet. */
function Forwarded({ line, newId, canMove }: { line: ForwardedLine; newId: string; canMove: boolean }) {
  const { session, href } = useClientRealm();
  const change = useChangeLine(session, line.id);
  const feedback = useActionFeedback(change, { errorDisplay: "inline" });
  const moved = line.whyb_number_id === newId;
  return (
    <li className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-3">
      <div className="min-w-0">
        <p className="text-body tabular-nums text-ink">{formatPhone(line.e164)}</p>
        <p className="text-meta text-ink-muted">
          {moved ? "Dial the new code on that phone, then test it." : "Still goes to your old number."}
        </p>
      </div>
      {moved ? (
        <Link
          href={href(`/c/${session.orgSlug}/phone-number?section=${EXISTING_SECTION}`)}
          className={SECONDARY_BUTTON_SM}
        >
          Get the code and test
        </Link>
      ) : (
        <ActionButton
          variant="secondary-sm"
          status={feedback.status}
          pendingLabel="Changing…"
          disabled={!canMove}
          onClick={() =>
            feedback.run({
              line_kind: line.line_kind,
              carrier: line.carrier,
              mode: line.mode,
              ring_seconds: line.ring_seconds,
              whyb_number_id: newId,
            })
          }
        >
          Send it to the new number
        </ActionButton>
      )}
      <ProblemNotice error={change.error} />
    </li>
  );
}

/** Where numbers are not picked and paid for on this screen: ask, and the task above starts. */
export function AskForANumber() {
  const { session } = useClientRealm();
  const ask = useAskForNumber(session);
  const feedback = useActionFeedback(ask, { errorDisplay: "inline" });
  const write = useWriteAccess(session, "org:manage", "ask for a number");
  return (
    <NoticeBox
      tone="neutral"
      title="Get a number in your business's name"
      action={
        <ActionButton
          variant="primary-sm"
          status={feedback.status}
          pendingLabel="Asking…"
          successLabel="Asked"
          disabled={!write.allowed}
          onClick={() => feedback.run()}
        >
          Ask for a number
        </ActionButton>
      }
    >
      <p className="mt-1">We get it for you and show each step here.</p>
      <ProblemNotice error={ask.error} />
    </NoticeBox>
  );
}
