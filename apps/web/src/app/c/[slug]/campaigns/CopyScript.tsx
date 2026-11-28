"use client";

import { useEffect, useState } from "react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { FIELD, ProblemNotice, SECONDARY_BUTTON_SM, Skeleton } from "@/components/ui";
import { CopyButton } from "@/components/interior/copy-button";
import { ModalDialog } from "@/components/modalDialog";

import { useCopyScript, usePasteScript, useScriptCopySources, type ScriptCopySource } from "@/lib/api/campaignWorkspace";
import type { CallScript } from "@/lib/api/script";
import { useClientRealm } from "@/lib/api/session";

const KIND_WORDS: Record<ScriptCopySource["kind"], string> = { campaign: "Campaign", inbound_line: "Line" };

/**
 * START FROM ANOTHER SCRIPT (W6.4): copy a script this account already has, from a campaign or
 * an inbound line, or paste one copied elsewhere. Either arrives as a draft with Keep and
 * Discard, like Pip's, so nothing changes on calls until it is kept; the notices are written
 * again for this campaign once it is.
 */
export function CopyScript({
  campaignId,
  script,
  canWrite,
  refusal,
  busy,
}: {
  campaignId: string;
  /** This campaign's script, which Copy this script gives as text. */
  script: CallScript | null;
  canWrite: boolean;
  refusal: string | undefined;
  /** A draft is being written or waits for review: a copy would replace it. */
  busy: boolean;
}) {
  const [open, setOpen] = useState<"copy" | "paste" | null>(null);
  const disabled = !canWrite || busy;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <button
        type="button"
        className={SECONDARY_BUTTON_SM}
        disabled={disabled}
        title={busy ? "Keep or discard the draft first." : refusal}
        aria-haspopup="dialog"
        onClick={() => setOpen("copy")}
      >
        Start from another script
      </button>
      <button
        type="button"
        className={SECONDARY_BUTTON_SM}
        disabled={disabled}
        title={busy ? "Keep or discard the draft first." : refusal}
        aria-haspopup="dialog"
        onClick={() => setOpen("paste")}
      >
        Paste a script
      </button>
      {script && <CopyButton variant="text" label="Copy this script" value={JSON.stringify(script)} />}
      {open === "copy" && <PickSource campaignId={campaignId} onClose={() => setOpen(null)} />}
      {open === "paste" && <PasteDialog campaignId={campaignId} onClose={() => setOpen(null)} />}
    </div>
  );
}

function PickSource({ campaignId, onClose }: { campaignId: string; onClose: () => void }) {
  const { session } = useClientRealm();
  const sources = useScriptCopySources(session, campaignId, true);
  const copy = useCopyScript(session, campaignId);
  const feedback = useActionFeedback(copy, {
    errorDisplay: "inline",
    successToast: "Copied. Check it, then keep it.",
  });
  useEffect(() => {
    if (feedback.status === "success") onClose();
  }, [feedback.status, onClose]);
  return (
    <ModalDialog
      title="Start from another script"
      description="Pick one. It comes in as a draft for you to check."
      onClose={() => {
        if (!copy.isPending) onClose();
      }}
      actions={
        <ActionButton variant="secondary" onClick={onClose} disabled={copy.isPending}>
          Cancel
        </ActionButton>
      }
    >
      <div className="mt-4">
        {copy.error != null && <ProblemNotice error={copy.error} />}
        {sources.isPending ? (
          <Skeleton rows={3} />
        ) : sources.isError ? (
          <ProblemNotice error={sources.error} onRetry={() => sources.refetch()} />
        ) : sources.data.length === 0 ? (
          <p className="text-body text-ink-muted">No other campaign or line has a script yet.</p>
        ) : (
          <ul className="divide-y divide-line">
            {sources.data.map((source) => (
              <li key={`${source.kind}-${source.id}`} className="flex items-center justify-between gap-3 py-2">
                <span className="min-w-0">
                  <span className="block break-words text-body text-ink">{source.name}</span>
                  <span className="block text-meta text-ink-muted">
                    {KIND_WORDS[source.kind]} · {source.steps === 1 ? "1 step" : `${source.steps} steps`}
                  </span>
                </span>
                <ActionButton
                  variant="secondary-sm"
                  status={copy.variables?.id === source.id ? feedback.status : "idle"}
                  pendingLabel="Copying"
                  successLabel="Copied"
                  disabled={copy.isPending}
                  onClick={() => feedback.run({ kind: source.kind, id: source.id })}
                >
                  Use this
                </ActionButton>
              </li>
            ))}
          </ul>
        )}
      </div>
    </ModalDialog>
  );
}

function PasteDialog({ campaignId, onClose }: { campaignId: string; onClose: () => void }) {
  const { session } = useClientRealm();
  const paste = usePasteScript(session, campaignId);
  const feedback = useActionFeedback(paste, {
    errorDisplay: "inline",
    successToast: "Pasted. Check it, then keep it.",
  });
  const [text, setText] = useState("");
  useEffect(() => {
    if (feedback.status === "success") onClose();
  }, [feedback.status, onClose]);
  return (
    <ModalDialog
      title="Paste a script"
      description="Paste the text Copy this script gave you. We check it like any script."
      onClose={() => {
        if (!paste.isPending) onClose();
      }}
      actions={
        <>
          <ActionButton variant="secondary" onClick={onClose} disabled={paste.isPending}>
            Cancel
          </ActionButton>
          <ActionButton
            status={feedback.status}
            pendingLabel="Checking"
            successLabel="Pasted"
            disabled={text.trim().length < 2}
            onClick={() => feedback.run(text.trim())}
          >
            Check it
          </ActionButton>
        </>
      }
    >
      <div className="mt-4 space-y-3">
        <label className="block text-meta font-medium text-ink">
          The script
          <textarea
            className={`${FIELD} mt-1 block font-mono`}
            rows={8}
            value={text}
            disabled={paste.isPending}
            onChange={(e) => setText(e.target.value)}
          />
        </label>
        {paste.error != null && <ProblemNotice error={paste.error} />}
      </div>
    </ModalDialog>
  );
}
