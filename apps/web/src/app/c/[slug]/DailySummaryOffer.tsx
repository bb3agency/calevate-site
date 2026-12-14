"use client";

import { ActionButton, useActionFeedback } from "@/components/arc/feedback";
import { Panel } from "@/components/console/panel";
import { ProblemNotice } from "@/components/ui";
import type { Session } from "@/lib/api/client";
import { useWriteAccess } from "@/lib/api/hooks";
import { useDailySummary, useSetDailySummary } from "@/lib/api/proof";

/**
 * The daily summary, OFFERED (D-944): one line and one button on the home screen while the
 * owner has not turned it on. Off by default for every account, so nobody gets a message
 * they did not ask for; shown only to the owner, who may switch it, and gone once it is on.
 * Turning it off again is on Settings, Alerts.
 */
export function DailySummaryOffer({ session }: { session: Session }) {
  const write = useWriteAccess(session, "org:manage", "turn the daily summary on");
  const state = useDailySummary(session, { enabled: write.allowed });
  const save = useSetDailySummary(session);
  // The offer disappears once the switch is on, so the success is said in a toast.
  const saveFeedback = useActionFeedback(save, {
    errorDisplay: "inline",
    successToast: "Daily summary on",
    successDescription: "Turn it off in Settings, Alerts.",
  });
  if (!write.allowed) return null;
  if (state.isError) {
    return (
      <Panel>
        <ProblemNotice error={state.error} onRetry={() => void state.refetch()} />
      </Panel>
    );
  }
  // Still asking is not an answer, and an offer before it would be one to a switch already on.
  if (state.isPending || state.data.enabled) return null;
  return (
    // `gap`, not `space-y`: ActionButton renders a screen-reader status span after the
    // button, so `space-y` gave the button a bottom margin and the block 8px more room
    // below than above.
    <Panel className="flex flex-col items-start gap-3">
      <p className="text-body text-ink">Get a summary of each day, every evening.</p>
      {save.error != null && <ProblemNotice error={save.error} />}
      <ActionButton
        type="button"
        variant="secondary"
        status={saveFeedback.status}
        pendingLabel="Turning it on…"
        onClick={() => saveFeedback.run(true)}
      >
        Send me a daily summary
      </ActionButton>
    </Panel>
  );
}
