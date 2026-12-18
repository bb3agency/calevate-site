"use client";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { NoticeBox, ProblemNotice } from "@/components/ui";
import { Why } from "@/components/why";
import { useEmailHealth, useRetryEmail, type BouncingAddress } from "@/lib/api/emailHealth";
import { useClientSession } from "@/lib/api/session";

const WHY: Record<BouncingAddress["reason"], string> = {
  bounced: "The mailbox refused our emails, so we stopped sending to it.",
  spam: "Our emails to it were marked as spam, so we stopped sending to it.",
  blocked: "Earlier emails to it failed, so we stopped sending to it.",
};

/**
 * One line per address of this account that our email service stopped delivering to
 * (D-1130), with one button: try again once the mailbox works. Nothing while none bounce, and
 * nothing while the read is loading or failed: this is a warning, not the page's content.
 */
export function EmailBouncing({ canWrite, reason }: { canWrite: boolean; reason: string | null }) {
  const session = useClientSession();
  const health = useEmailHealth(session);
  const bouncing = health.data?.bouncing ?? [];
  if (bouncing.length === 0) return null;
  return (
    <div className="space-y-2">
      {bouncing.map((entry) => (
        <BouncingRow key={entry.address} entry={entry} canWrite={canWrite} reason={reason} />
      ))}
    </div>
  );
}

function BouncingRow({
  entry,
  canWrite,
  reason,
}: {
  entry: BouncingAddress;
  canWrite: boolean;
  reason: string | null;
}) {
  const session = useClientSession();
  const retry = useRetryEmail(session);
  const feedback = useActionFeedback(retry, { errorDisplay: "inline", successToast: "We'll send there again" });
  return (
    <NoticeBox
      tone="warn"
      role="status"
      title={<span className="[overflow-wrap:anywhere]">{`Emails to ${entry.address} are bouncing`}</span>}
      action={
        <ActionButton
          variant="secondary-sm"
          status={feedback.status}
          pendingLabel="Trying"
          successLabel="Trying again"
          disabled={!canWrite}
          title={reason ?? undefined}
          onClick={() => feedback.run(entry.address)}
        >
          Try again
        </ActionButton>
      }
    >
      <Why>
        <p>{WHY[entry.reason]}</p>
        <p>Check the address can receive email, then press Try again. If it still fails, it shows here again.</p>
        <p>To use a different address, ask us.</p>
      </Why>
      {retry.error != null ? <ProblemNotice error={retry.error} /> : null}
    </NoticeBox>
  );
}
