"use client";

import { Plus } from "lucide-react";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { ProblemNotice } from "@/components/ui";
import type { Session } from "@/lib/api/client";
import { callsAtOnce, useAddCallLines, useMyCallLines } from "@/lib/api/callLines";
import { useWriteAccess } from "@/lib/api/hooks";
import { formatINRExact } from "@/lib/numberDisplay";

/**
 * ADD A LINE YOURSELF (W6.6): one more call at once, up to the server's `self_serve_up_to`,
 * applied at once while the shared pool has room. Past that, or with the pool busy, the
 * server sends it to our team and says so; the price of a line past the self-serve ones is
 * the founder's console figure, "not available yet" until it is set.
 */
export function AddCallLine({ session }: { session: Session }) {
  const lines = useMyCallLines(session);
  const add = useAddCallLines(session);
  const write = useWriteAccess(session, "org:manage", "add calls at once");
  const feedback = useActionFeedback(add, {
    errorDisplay: "inline",
    successToast: (out) =>
      out.outcome === "raised" ? `Added. You now have ${callsAtOnce(out.call_lines)}.` : "Sent to our team",
  });
  const data = lines.data;
  if (!data || data.on_trial) return null;

  const upTo = data.self_serve_up_to;
  const price = data.extra_line_inr_per_month;
  const canAdd = data.call_lines < upTo;
  const queued = add.data?.outcome === "queued" ? add.data.reason : null;
  return (
    <div className="space-y-2 py-3">
      {canAdd ? (
        <ActionButton
          variant="secondary-sm"
          status={feedback.status}
          pendingLabel="Adding"
          successLabel={add.data?.outcome === "queued" ? "Sent" : "Added"}
          disabled={!write.allowed || data.being_applied}
          title={write.allowed ? undefined : (write.reason ?? undefined)}
          onClick={() => feedback.run(data.call_lines + 1)}
        >
          <Plus aria-hidden className="h-4 w-4" />
          {`Add a line (up to ${upTo})`}
        </ActionButton>
      ) : null}
      {data.being_applied && <p className="text-meta text-ink-muted">A change to your lines is being applied.</p>}
      {queued && (
        <p role="status" className="text-meta text-ink">
          {queued}
        </p>
      )}
      {add.error != null && <ProblemNotice error={add.error} />}
      <p className="text-meta text-ink-muted">
        {`More than ${upTo} at once: `}
        {price ? `${formatINRExact(price)} a month for each extra line. Our team sets it up.` : "price not available yet."}
      </p>
    </div>
  );
}
