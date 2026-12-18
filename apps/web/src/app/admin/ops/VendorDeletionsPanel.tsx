"use client";

import { useState } from "react";

import { StatusPill, sentenceCase } from "@/components/admin/kit";
import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { RadioGroup } from "@/components/arc/radio-group";
import { Drawer } from "@/components/console/drawer";
import { CopyButton } from "@/components/interior/copy-button";
import {
  Disclosure,
  FIELD,
  FIELD_HINT,
  FIELD_LABEL,
  ProblemNotice,
  SECONDARY_BUTTON_SM,
  Skeleton,
  formatISTDate,
  type NoticeTone,
} from "@/components/ui";
import {
  useMarkDeletionSent,
  useRecordDeletionAnswer,
  useVendorDeletions,
  type VendorAnswer,
  type VendorDeletion,
} from "@/lib/api/vendorDeletions";

import type { OpsAccess } from "./opsAccess";
import { ToolFold } from "./ToolFold";

/**
 * COPIES ONLY A VENDOR CAN DELETE. Primary job: *ask for each one, then record the answer.*
 *
 * An erasure removes everything we hold and leaves a row here for each vendor whose copy no API
 * reaches (`runbooks/processor-erasure.md`). Nothing is sent from here: the operator sends the
 * message, so the drawer gives them its words and the vendor's ids to paste, then the two steps
 * in the order the server accepts them.
 */
export function VendorDeletionsPanel({ access }: { access: OpsAccess }) {
  const board = useVendorDeletions(access.allowed);
  const [openId, setOpenId] = useState<string | null>(null);
  if (!access.allowed) return null;
  const waiting = board.data?.waiting ?? [];
  const open = waiting.find((row) => row.task_id === openId);
  return (
    <ToolFold
      id="vendor-deletions"
      title="Deletions to ask for"
      read={board.error ? "failed" : board.data ? "read" : "reading"}
      owed={waiting.length > 0}
      state={
        board.data ? (
          <StatusPill tone={waiting.some((row) => stateOf(row).tone === "stop") ? "stop" : waiting.length > 0 ? "warn" : "ok"}>
            {waiting.length} waiting
          </StatusPill>
        ) : null
      }
      description="Copies only the vendor can delete. Ask in writing, then record the answer."
      info={
        <p>
          We have deleted everything we hold for these people and clients. Do not tell anyone a
          vendor&apos;s copy is gone until it is confirmed here.
        </p>
      }
    >
      {board.error ? (
        <ProblemNotice error={board.error} onRetry={() => void board.refetch()} />
      ) : !board.data ? (
        <Skeleton rows={2} />
      ) : (
        <div className="space-y-4">
          {waiting.length === 0 ? (
            <p className="text-body text-ink-muted">Nothing to ask for.</p>
          ) : (
            <ul className="divide-y divide-line" aria-label="Deletions to ask for">
              {waiting.map((row) => (
                <li key={row.task_id} className="flex flex-wrap items-center gap-x-3 gap-y-2 py-3 first:pt-0 last:pb-0">
                  <div className="min-w-0 basis-full sm:flex-1 sm:basis-60">
                    <p className="text-body font-semibold text-ink">{row.holder}</p>
                    <p className="text-meta text-ink-muted [overflow-wrap:anywhere]">
                      {sentenceCase(scopeWords(row))}. Erased here {formatISTDate(row.opened_at)}.
                    </p>
                  </div>
                  <StatusPill tone={stateOf(row).tone}>{stateOf(row).text}</StatusPill>
                  <button
                    type="button"
                    className={SECONDARY_BUTTON_SM}
                    aria-label={`${row.status === "open" ? "Ask" : "Record the answer of"} ${row.holder} about ${scopeWords(row)}`}
                    onClick={() => setOpenId(row.task_id)}
                  >
                    {row.status === "open" ? "Ask" : "Record the answer"}
                  </button>
                </li>
              ))}
            </ul>
          )}
          {board.data.answered.length > 0 && (
            <Disclosure
              variant="inline"
              headingLevel={3}
              title={`Answered in the last ${board.data.answered_shown_days} days (${board.data.answered.length})`}
            >
              <ul className="mt-2 divide-y divide-line">
                {board.data.answered.map((row) => (
                  <li key={row.task_id} className="space-y-1 py-3">
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                      <p className="text-body text-ink">
                        {row.holder}, {scopeWords(row)}
                      </p>
                      <StatusPill tone={row.status === "confirmed" ? "ok" : "stop"}>
                        {row.status === "confirmed" ? "Deleted" : "Refused"}
                      </StatusPill>
                      <span className="text-meta text-ink-muted">{formatISTDate(row.answered_at)}</span>
                    </div>
                    {row.note && (
                      <p className="text-meta text-ink-muted [overflow-wrap:anywhere]">{row.note}</p>
                    )}
                  </li>
                ))}
              </ul>
            </Disclosure>
          )}
        </div>
      )}
      {open && <DeletionDrawer key={open.task_id} row={open} onClose={() => setOpenId(null)} />}
    </ToolFold>
  );
}

function scopeWords(row: VendorDeletion): string {
  return row.scope === "one_person" ? `one caller of ${row.client}` : `everything of ${row.client}`;
}

function stateOf(row: VendorDeletion): { text: string; tone: NoticeTone } {
  const late = new Date(row.due_at).getTime() < Date.now();
  if (row.email_unconfirmed) return { text: "Email may not have gone", tone: "stop" };
  if (row.status === "open") return { text: late ? "Not asked, late" : "Not asked", tone: late ? "stop" : "warn" };
  return { text: late ? "No answer, late" : "Waiting for an answer", tone: late ? "warn" : "neutral" };
}

function messageOf(row: VendorDeletion): string {
  return row.vendor_refs.length === 0 ? row.ask : `${row.ask}\n\n${row.vendor_refs.join("\n")}`;
}

function DeletionDrawer({ row, onClose }: { row: VendorDeletion; onClose: () => void }) {
  const holder = row.holder.replace(/^The /, "the ");
  return (
    <Drawer
      open
      onClose={onClose}
      title={row.status === "open" ? `Ask ${holder}` : `The answer from ${holder}`}
      description={`About ${scopeWords(row)}.`}
    >
      <div className="space-y-8">
        <section aria-labelledby="deletion-message" className="space-y-3">
          <div className="flex items-center justify-between gap-3">
            <h3 id="deletion-message" className="text-body font-semibold text-ink">
              {row.status === "open" ? "What to send" : "What was asked"}
            </h3>
            <CopyButton value={messageOf(row)} label="Copy the message" variant="text" />
          </div>
          <p className="text-body text-ink">{row.ask}</p>
          {row.vendor_refs.length > 0 && (
            <ul
              aria-label="Ids to quote"
              className="max-h-40 space-y-0.5 overflow-y-auto border-l-2 border-line pl-3 font-mono text-meta text-ink-muted [overflow-wrap:anywhere]"
            >
              {row.vendor_refs.map((ref) => (
                <li key={ref}>{ref}</li>
              ))}
            </ul>
          )}
        </section>
        {row.status === "open" ? <SentStep row={row} /> : <AnswerStep row={row} onDone={onClose} />}
      </div>
    </Drawer>
  );
}

function SentStep({ row }: { row: VendorDeletion }) {
  const sent = useMarkDeletionSent(row);
  const feedback = useActionFeedback(sent, { errorDisplay: "inline" });
  const [reference, setReference] = useState("");
  return (
    <form
      className="space-y-4"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (!sent.isPending) sent.mutate(reference);
      }}
    >
      {row.email_unconfirmed && (
        <p className="text-meta text-ink-muted">
          Not sure this email went. Check sent mail for {row.task_id}; if missing, send it
          yourself. It is not emailed again by itself.
        </p>
      )}
      <label className="block">
        <span className={FIELD_LABEL}>Their ticket number (optional)</span>
        <input
          className={FIELD}
          value={reference}
          maxLength={200}
          onChange={(event) => setReference(event.target.value)}
        />
      </label>
      {sent.error && <ProblemNotice error={sent.error} />}
      <ActionButton type="submit" status={feedback.status} successLabel="Saved" className="max-sm:w-full max-sm:justify-center">
        I have sent it
      </ActionButton>
    </form>
  );
}

function AnswerStep({ row, onDone }: { row: VendorDeletion; onDone: () => void }) {
  const answer = useRecordDeletionAnswer(row);
  const feedback = useActionFeedback(answer, {
    errorDisplay: "inline",
    successToast: (_data, sent) => (sent.outcome === "confirmed" ? "Recorded as deleted" : "Recorded as refused"),
  });
  const [outcome, setOutcome] = useState<VendorAnswer["outcome"] | null>(null);
  const [note, setNote] = useState("");
  return (
    <form
      className="space-y-4"
      noValidate
      onSubmit={(event) => {
        event.preventDefault();
        if (outcome === null || answer.isPending) return;
        answer.mutate({ outcome, note: note.trim() }, { onSuccess: onDone });
      }}
    >
      <p className="text-meta text-ink-muted">
        Sent {formatISTDate(row.requested_at)}
        {row.emailed_to ? ` by email to ${row.emailed_to}` : ""}
        {row.vendor_reference ? `, ticket ${row.vendor_reference}` : ""}.
      </p>
      <RadioGroup
        label="What they answered"
        options={[
          { value: "confirmed", label: "Deleted", hint: "They wrote that it is gone." },
          { value: "refused", label: "Refused", hint: "They said they cannot. Tell the client." },
        ]}
        value={outcome}
        onChange={(value) => setOutcome(value === "confirmed" ? "confirmed" : "refused")}
      />
      <label className="block">
        <span className={FIELD_LABEL}>Proof</span>
        <textarea
          className={FIELD}
          rows={3}
          maxLength={2000}
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
        <span className={FIELD_HINT}>What they wrote, the date, and where the message is kept. Cannot be changed later.</span>
      </label>
      {answer.error && <ProblemNotice error={answer.error} />}
      <ActionButton
        type="submit"
        status={feedback.status}
        successLabel="Saved"
        className="max-sm:w-full max-sm:justify-center"
        disabled={outcome === null || note.trim().length < 3}
      >
        Save the answer
      </ActionButton>
    </form>
  );
}
